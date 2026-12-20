//! Retrieval over one caller-authorized set of candidates. No network,
//! cross-request cache or language binding dependencies.
#![forbid(unsafe_code)]

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RankError {
    InvalidDimension,
    InvalidScore,
    InvalidIndex,
    DuplicateIndex,
}

/// Strict for new callers. The legacy Python API keeps its own conventions.
pub fn cosine(a: &[f64], b: &[f64]) -> Result<f64, RankError> {
    if a.is_empty() || a.len() != b.len() {
        return Err(RankError::InvalidDimension);
    }
    let (mut ab, mut aa, mut bb) = (0., 0., 0.);
    for (x, y) in a.iter().zip(b) {
        ab += x * y;
        aa += x * x;
        bb += y * y;
    }
    finish_cosine(ab, aa.sqrt(), bb.sqrt())
}

fn finish_cosine(ab: f64, norm_a: f64, norm_b: f64) -> Result<f64, RankError> {
    let denom = norm_a * norm_b;
    if !(ab.is_finite() && denom.is_finite()) {
        return Err(RankError::InvalidScore);
    }
    if norm_a == 0. || norm_b == 0. {
        return Ok(0.);
    }
    let sim = ab / denom;
    if !sim.is_finite() {
        return Err(RankError::InvalidScore);
    }
    Ok(sim.clamp(-1., 1.))
}

/// Immutable snapshot of one ordered candidate set. Cache norms separately so
/// the dot product has the same evaluation order as the one-shot implementation.
pub struct CandidateMatrix {
    width: usize,
    values: Vec<f64>,
    norms: Vec<f64>,
}

fn norm(row: &[f64]) -> Result<f64, RankError> {
    let value = row.iter().map(|x| x * x).sum::<f64>().sqrt();
    if !value.is_finite() {
        return Err(RankError::InvalidScore);
    }
    Ok(value)
}

impl CandidateMatrix {
    pub fn new(rows: &[Vec<f64>]) -> Result<Self, RankError> {
        let width = rows.first().ok_or(RankError::InvalidDimension)?.len();
        if width == 0 || rows.iter().any(|row| row.len() != width) {
            return Err(RankError::InvalidDimension);
        }
        let norms = rows.iter().map(|row| norm(row)).collect::<Result<_, _>>()?;
        Ok(Self {
            width,
            values: rows.concat(),
            norms,
        })
    }

    pub fn scores(&self, query: &[f64]) -> Result<Vec<f64>, RankError> {
        if query.len() != self.width {
            return Err(RankError::InvalidDimension);
        }
        let length = norm(query)?;
        self.values
            .chunks_exact(self.width)
            .zip(&self.norms)
            .map(|(row, &other)| {
                let dot = query.iter().zip(row).map(|(a, b)| a * b).sum();
                finish_cosine(dot, length, other)
            })
            .collect()
    }
}

/// Return indices into the original authorized list. Sparse lexical ranks and
/// absent vectors remain distinct. Each input contributes at most one vote.
/// Exact phrase matches win, then reciprocal rank, lexical order and input order.
pub fn hybrid_order(
    lexical: &[usize],
    semantic: &[Option<f64>],
    exact: &[bool],
    limit: usize,
) -> Result<Vec<usize>, RankError> {
    let n = semantic.len();
    if exact.len() != n {
        return Err(RankError::InvalidDimension);
    }
    let mut positions = vec![usize::MAX; n];
    let mut points = vec![0.; n];
    for (position, &i) in lexical.iter().enumerate() {
        let prior = positions.get_mut(i).ok_or(RankError::InvalidIndex)?;
        if *prior != usize::MAX {
            return Err(RankError::DuplicateIndex);
        }
        *prior = position;
        points[i] = 1. / (11. + position as f64);
    }
    let mut by_score = Vec::new();
    for (index, score) in semantic.iter().enumerate() {
        if let Some(value) = score {
            if !value.is_finite() {
                return Err(RankError::InvalidScore);
            }
            by_score.push((index, if *value == 0. { 0. } else { *value }));
        }
    }
    by_score.sort_by(|a, b| b.1.total_cmp(&a.1));
    for (position, (i, _)) in by_score.into_iter().enumerate() {
        points[i] += 1. / (11. + position as f64);
    }
    let mut result: Vec<usize> = (0..n).filter(|&i| points[i] > 0.).collect();
    result.sort_by(|&a, &b| {
        exact[b]
            .cmp(&exact[a])
            .then_with(|| points[b].total_cmp(&points[a]))
            .then_with(|| positions[a].cmp(&positions[b]))
    });
    result.truncate(limit);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserve_sparse_candidates_exact_names_and_stable_ties() {
        let scores = [Some(0.8), None, Some(0.9), None];
        assert_eq!(
            hybrid_order(&[0, 1], &scores, &[false, true, false, true], 8),
            Ok(vec![1, 0, 2])
        );
        assert_eq!(
            hybrid_order(&[2, 0], &[Some(1.), None, Some(0.1)], &[false; 3], 1),
            Ok(vec![2])
        );
        assert_eq!(
            hybrid_order(&[], &[Some(-0.), Some(0.)], &[false; 2], 2),
            Ok(vec![0, 1])
        );
        assert_eq!(hybrid_order(&[], &[None; 2], &[true; 2], 2), Ok(vec![]));
        assert_eq!(hybrid_order(&[0], &[None], &[true], 0), Ok(vec![]));
    }

    #[test]
    fn malformed_rankings_are_errors() {
        assert_eq!(
            hybrid_order(&[0, 0], &[None], &[false], 2),
            Err(RankError::DuplicateIndex)
        );
        assert_eq!(
            hybrid_order(&[1], &[None], &[false], 2),
            Err(RankError::InvalidIndex)
        );
        assert_eq!(
            hybrid_order(&[], &[None], &[], 2),
            Err(RankError::InvalidDimension)
        );
        assert_eq!(
            hybrid_order(&[], &[Some(f64::NAN)], &[true], 0),
            Err(RankError::InvalidScore)
        );
    }

    #[test]
    fn strict_cosine_preserves_zero_and_rejects_invalid_data() {
        assert_eq!(cosine(&[1.], &[2.]), Ok(1.));
        assert_eq!(cosine(&[1.], &[-2.]), Ok(-1.));
        assert_eq!(cosine(&[0.], &[2.]), Ok(0.));
        assert_eq!(cosine(&[0.], &[2., 3.]), Err(RankError::InvalidDimension));
        assert_eq!(cosine(&[], &[]), Err(RankError::InvalidDimension));
        assert_eq!(cosine(&[f64::NAN], &[2.]), Err(RankError::InvalidScore));
    }
}
pub mod command;
pub mod cypher;

#[cfg(test)]
mod matrix_tests {
    use super::*;

    #[test]
    fn reusable_rows_match_single_cosine() -> Result<(), RankError> {
        let rows = vec![vec![1., 2.], vec![-1., -2.], vec![0., 0.], vec![1., 2.]];
        let index = CandidateMatrix::new(&rows)?;
        for q in &rows {
            for (score, row) in index.scores(q)?.iter().zip(&rows) {
                assert_eq!(*score, cosine(q, row)?);
            }
        }
        assert_eq!(index.scores(&[1.]), Err(RankError::InvalidDimension));
        assert_eq!(index.scores(&[f64::NAN, 0.]), Err(RankError::InvalidScore));
        assert!(CandidateMatrix::new(&[]).is_err());
        assert!(CandidateMatrix::new(&[vec![]]).is_err());
        assert!(CandidateMatrix::new(&[vec![1.], vec![1., 2.]]).is_err());
        assert!(CandidateMatrix::new(&[vec![f64::INFINITY]]).is_err());
        Ok(())
    }
}
