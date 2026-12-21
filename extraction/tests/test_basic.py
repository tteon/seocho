import sys

from ..collector import DataCollector


def test_data_collector():
    data = DataCollector(use_mock=True).collect_raw_data()
    assert len(data) == 3
    assert all(row["id"] and row["content"] for row in data)
    assert {row["source"] for row in data} == {"mock_corpus"}
    assert {row["category"] for row in data} == {"equipment", "observations", "units"}


def test_collector_keeps_all_domains_by_default(monkeypatch):
    import pandas as pd

    monkeypatch.setitem(sys.modules, "datasets", None)
    monkeypatch.setenv("BENCHMARK_DATASET_URL", "hf://datasets/example/records.parquet")
    records = pd.DataFrame(
        [
            {"id": "1", "text": "Terms of use", "category": "Legal"},
            {"id": "2", "text": "Pump log", "category": "equipment"},
        ]
    )
    monkeypatch.setattr(pd, "read_parquet", lambda _: records)
    collector = DataCollector()
    data = collector.collect_raw_data()
    assert [row["id"] for row in data] == ["1", "2"]
    assert {row["source"] for row in data} == {"external_corpus"}
    collector.target_categories = ["equipment"]
    assert [row["id"] for row in collector.collect_raw_data()] == ["2"]
