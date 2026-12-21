import os
import logging
import pandas as pd
from typing import List, Dict

logger = logging.getLogger(__name__)


class DataCollector:
    def __init__(self, use_mock: bool = False):
        self.use_mock = use_mock
        self.dataset_url = os.getenv("BENCHMARK_DATASET_URL", "").strip()
        self.target_categories: List[str] = []

    def collect_raw_data(self) -> List[Dict]:
        """
        Collects data from a configured external dataset or returns mock data.
        Returns a list of dicts with standard keys: id, content, category, source.
        """
        df = None

        if self.use_mock:
            logger.info("Generating sample equipment readings")
            df = pd.DataFrame(
                [
                    {
                        "id": "mock_1",
                        "category": "equipment",
                        "text": "Pump P7 has sensor S1.",
                    },
                    {
                        "id": "mock_2",
                        "category": "observations",
                        "text": "Sensor S1 recorded reading R1.",
                    },
                    {
                        "id": "mock_3",
                        "category": "units",
                        "text": "Reading R1 measured 21.5 degrees Celsius.",
                    },
                ]
            )
        else:
            if not self.dataset_url:
                logger.error(
                    "BENCHMARK_DATASET_URL is not set; refusing to load an external benchmark corpus."
                )
                return []
            logger.info("Loading dataset from %s...", self.dataset_url)
            try:
                if "hf://datasets/" in self.dataset_url:
                    df = pd.read_parquet(self.dataset_url)
                else:
                    from datasets import load_dataset

                    ds = load_dataset(self.dataset_url, split="train")
                    df = ds.to_pandas()

            except Exception as e:
                logger.error("Error loading dataset: %s", e)
                return []

        # Common Processing Logic
        try:
            if "category" not in df.columns:
                logger.info(
                    "Refining schema: 'category' column missing, defaulting to 'general'."
                )
                df["category"] = "general"

            if "references" not in df.columns:
                potential_cols = ["text", "content", "document"]
                for c in potential_cols:
                    if c in df.columns:
                        df["references"] = df[c]
                        break

            if "references" not in df.columns:
                logger.error(
                    "Could not find content column. Available: %s", list(df.columns)
                )
                return []

            if "category" in df.columns and self.target_categories:
                filtered_df = df[df["category"].isin(self.target_categories)]
                if len(filtered_df) == 0:
                    logger.warning(
                        "Filtering resulted in 0 rows. Using all data instead."
                    )
                    filtered_df = df
            else:
                filtered_df = df

            logger.info("Processing %d rows.", len(filtered_df))

            data = []
            for idx, row in filtered_df.iterrows():
                doc_id = row.get("_id", row.get("id", f"doc_{idx}"))

                content_raw = row["references"]
                if isinstance(content_raw, list) or hasattr(content_raw, "tolist"):
                    content = "\n".join([str(r) for r in content_raw])
                else:
                    content = str(content_raw)

                item = {
                    "id": str(doc_id)[:50],
                    "content": content,
                    "category": row.get("category", "general"),
                    "source": "external_corpus" if not self.use_mock else "mock_corpus",
                }
                data.append(item)

            return data

        except Exception as e:
            logger.error("Error processing data: %s", e)
            return []
