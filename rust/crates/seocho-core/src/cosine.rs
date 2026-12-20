use pyo3::prelude::*;

/// Compute cosine similarity between two vectors.
/// Returns 0.0 for empty or mismatched-length inputs.
#[pyfunction]
pub fn cosine_similarity(a: Vec<f64>, b: Vec<f64>) -> f64 {
    seocho_query::cosine(&a, &b).unwrap_or(0.0)
}

/// One query against a batch of already scoped candidates.
#[pyfunction]
pub fn score_candidates(
    py: Python<'_>,
    intent: Vec<f64>,
    candidates: Vec<Vec<f64>>,
) -> PyResult<Vec<f64>> {
    py.allow_threads(move || {
        candidates
            .iter()
            .map(|vector| seocho_query::cosine(&intent, vector).map_err(rank_error))
            .collect()
    })
}

fn rank_error(error: seocho_query::RankError) -> PyErr {
    pyo3::exceptions::PyValueError::new_err(format!("invalid ranking input: {error:?}"))
}

#[pyfunction]
pub fn hybrid_order(
    py: Python<'_>,
    lexical: Vec<usize>,
    semantic: Vec<Option<f64>>,
    exact: Vec<bool>,
    limit: usize,
) -> PyResult<Vec<usize>> {
    py.allow_threads(move || seocho_query::hybrid_order(&lexical, &semantic, &exact, limit))
        .map_err(rank_error)
}

/// Compute NxN cosine similarity matrix for a list of vectors.
/// Returns a list of lists (row-major).
#[pyfunction]
pub fn cosine_similarity_matrix(vecs: Vec<Vec<f64>>) -> Vec<Vec<f64>> {
    let n = vecs.len();
    if n == 0 {
        return vec![];
    }

    // Pre-compute norms
    let norms: Vec<f64> = vecs
        .iter()
        .map(|v| {
            let s: f64 = v.iter().map(|x| x * x).sum();
            s.sqrt()
        })
        .collect();

    let mut matrix = vec![vec![0.0_f64; n]; n];

    for i in 0..n {
        matrix[i][i] = 1.0;
        for j in (i + 1)..n {
            if norms[i] <= 0.0 || norms[j] <= 0.0 || vecs[i].len() != vecs[j].len() {
                continue;
            }
            let dot: f64 = vecs[i].iter().zip(vecs[j].iter()).map(|(a, b)| a * b).sum();
            let sim = (dot / (norms[i] * norms[j])).clamp(-1.0, 1.0);
            matrix[i][j] = sim;
            matrix[j][i] = sim;
        }
    }

    matrix
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_identical_vectors() {
        let a = vec![1.0, 0.0, 0.0];
        let b = vec![1.0, 0.0, 0.0];
        assert!((cosine_similarity(a, b) - 1.0).abs() < 1e-9);
    }

    #[test]
    fn test_orthogonal_vectors() {
        let a = vec![1.0, 0.0];
        let b = vec![0.0, 1.0];
        assert!(cosine_similarity(a, b).abs() < 1e-9);
    }

    #[test]
    fn test_opposite_vectors() {
        let a = vec![1.0, 0.0];
        let b = vec![-1.0, 0.0];
        assert!((cosine_similarity(a, b) + 1.0).abs() < 1e-9);
    }

    #[test]
    fn test_empty_vectors() {
        assert_eq!(cosine_similarity(vec![], vec![]), 0.0);
    }

    #[test]
    fn test_mismatched_length() {
        assert_eq!(cosine_similarity(vec![1.0], vec![1.0, 2.0]), 0.0);
    }

    #[test]
    fn test_matrix_3x3() {
        let vecs = vec![vec![1.0, 0.0], vec![0.0, 1.0], vec![1.0, 1.0]];
        let m = cosine_similarity_matrix(vecs);
        assert_eq!(m.len(), 3);
        assert!((m[0][0] - 1.0).abs() < 1e-9);
        assert!(m[0][1].abs() < 1e-9); // orthogonal
        let expected_02 = 1.0 / 2.0_f64.sqrt();
        assert!((m[0][2] - expected_02).abs() < 1e-9);
        assert_eq!(m[0][1], m[1][0]); // symmetric
    }
}

/// Native storage exclusively owned by the embedding scorer that prepared it.
#[pyclass(frozen, module = "seocho_core._native")]
pub struct CandidateMatrix(seocho_query::CandidateMatrix);

#[pymethods]
impl CandidateMatrix {
    #[new]
    fn new(py: Python<'_>, rows: Vec<Vec<f64>>) -> PyResult<Self> {
        py.allow_threads(move || seocho_query::CandidateMatrix::new(&rows))
            .map(Self)
            .map_err(rank_error)
    }

    fn scores(&self, py: Python<'_>, query: Vec<f64>) -> PyResult<Vec<f64>> {
        py.allow_threads(move || self.0.scores(&query))
            .map_err(rank_error)
    }
}
