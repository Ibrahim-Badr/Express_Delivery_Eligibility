import json
import logging
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from erp.config import SimulationConfig
from erp.generator import OrderGenerator
from erp.simulator import ErpSimulator
from erp.storage import RabbitMQWriter
from src.domain.entities import ModelEntity
from src.infra.database.postgres_order_repository import PostgresOrderRepository
from src.infra.local.file_model_repository import FileModelRepository
from src.infra.local.memory_broker import MemoryOrderBroker
from src.infra.local.memory_order_store import InMemoryOrderRepository, MemoryOrderStore
from src.infra.local.memory_prediction_store import MemoryPredictionStore
from src.infra.messaging.rabbitmq_broker import RabbitMQOrderBroker
from tests.conftest import FakePipeline


def test_memory_order_store_crud_and_training_data(
    tmp_path: Path, sample_order_dict: Dict[str, Any]
):
    csv_path = tmp_path / "orders.csv"
    store = MemoryOrderStore(data_path=csv_path)

    store.save("CMD-001", sample_order_dict)
    assert store.get("CMD-001") == sample_order_dict
    assert store.get("UNKNOWN") is None
    assert store.count() == 1
    assert len(store.get_all()) == 1

    orders, labels = store.get_training_data()
    assert csv_path.exists()
    assert len(orders) == len(labels)
    assert len(orders) > 0


def test_in_memory_order_repository_alias():
    repo = InMemoryOrderRepository()
    assert isinstance(repo, MemoryOrderStore)


def test_postgres_order_repository_crud(sample_order_dict: Dict[str, Any]):
    test_engine = create_engine("sqlite:///:memory:")
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    repo = PostgresOrderRepository(db_engine=test_engine, session_factory=test_session)

    assert repo.count() == 0
    assert repo.get("ERP-0001") is None

    repo.save("ERP-0001", sample_order_dict)
    assert repo.count() == 1

    fetched = repo.get("ERP-0001")
    assert fetched is not None
    assert fetched["order_id"] == "ERP-0001"
    assert fetched["distance_km"] == sample_order_dict["distance_km"]

    all_orders = repo.get_all()
    assert len(all_orders) == 1
    assert all_orders[0]["order_id"] == "ERP-0001"


def test_postgres_order_repository_migration_handling_and_training():
    test_engine = create_engine("sqlite:///:memory:")
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    repo = PostgresOrderRepository(db_engine=test_engine, session_factory=test_session)

    # Legacy order simulating pre-2015 NULL weekend and pre-2017 NULL preparation_time
    legacy_order = {
        "order_id": "ERP-00000001",
        "order_date": "2015-03-15",
        "hour": 14,
        "day_of_week": 6,  # Sunday -> weekend should be imputed as 1
        "weekend": None,  # NULL migration
        "distance_km": 12.5,
        "order_value_eur": 85.0,
        "weight_kg": 3.2,
        "stock_available": 1,
        "preparation_time_min": None,  # NULL migration
        "carrier_capacity": 35.0,  # Range from ERP simulator [5, 50]
        "weather": "rain",  # English category from ERP
        "delivery_zone": "suburb",  # English category from ERP
        "customer_type": "business",  # English category from ERP
    }
    repo.save("ERP-00000001", legacy_order)

    orders, labels = repo.get_training_data()
    assert len(orders) == 1
    assert len(labels) == 1

    cleaned_entity = orders[0]
    assert cleaned_entity.order_id == "ERP-00000001"
    assert cleaned_entity.weekend == 1  # Successfully imputed from day_of_week >= 5
    assert cleaned_entity.preparation_time_min > 0  # Successfully imputed median
    assert 0.0 <= cleaned_entity.carrier_capacity <= 1.0  # Successfully normalized
    assert cleaned_entity.weather == "pluie"  # Harmonized category
    assert cleaned_entity.delivery_zone == "banlieue"  # Harmonized category
    assert cleaned_entity.customer_type == "premium"  # Harmonized category
    assert labels[0] in [0, 1]


def test_memory_prediction_store_contract():
    store = MemoryPredictionStore()
    payload = {"order_id": "CMD-001", "express_eligible": True, "decision": "oui"}
    store.save("CMD-001", payload)

    assert store.get("CMD-001") == payload
    assert store.get("MISSING") is None
    assert len(store.list_all()) == 1


def test_file_model_repository_save_and_load(tmp_path: Path):
    repo = FileModelRepository(artifacts_dir=tmp_path)
    assert repo.is_available() is False

    card = ModelEntity(
        project="eligibilite-livraison-express",
        model_version="1.0.0",
        model_type="LogisticRegression",
        task="binary classification",
        target="express_eligible",
        threshold=0.5,
        features=["distance_km", "weight_kg"],
        metrics={"accuracy": 0.91, "roc_auc": 0.94},
    )
    pipeline = FakePipeline(positive_proba=0.8)
    repo.save(pipeline, card)

    assert repo.is_available() is True
    assert (tmp_path / "express_delivery_model.joblib").exists()
    assert (tmp_path / "metrics.json").exists()
    assert (tmp_path / "features.json").exists()
    assert (tmp_path / "model_card.json").exists()

    loaded_card = repo.load_model_card()
    assert loaded_card["metrics"]["roc_auc"] == 0.94


def test_file_model_repository_hot_reloads_when_artifacts_change(tmp_path: Path):
    reader_repo = FileModelRepository(artifacts_dir=tmp_path)
    writer_repo = FileModelRepository(artifacts_dir=tmp_path)

    initial_card = ModelEntity(
        project="eligibilite-livraison-express",
        model_version="1.0.0",
        model_type="LogisticRegression",
        task="binary classification",
        target="express_eligible",
        threshold=0.5,
        features=["distance_km"],
        metrics={"roc_auc": 0.85, "f1_score": 0.84},
    )
    writer_repo.save(FakePipeline(positive_proba=0.6), initial_card)

    assert reader_repo.load_pipeline().positive_proba == 0.6
    assert reader_repo.load_model_card()["metrics"]["roc_auc"] == 0.85

    updated_card = ModelEntity(
        project="eligibilite-livraison-express",
        model_version="1.0.1",
        model_type="LogisticRegression",
        task="binary classification",
        target="express_eligible",
        threshold=0.5,
        features=["distance_km"],
        metrics={"roc_auc": 0.92, "f1_score": 0.90},
    )
    writer_repo.save(FakePipeline(positive_proba=0.9), updated_card)

    # Ensure distinct mtime on fast filesystems so hot-reload detection triggers
    for path in (writer_repo.model_joblib_path, writer_repo.model_card_path):
        stat = path.stat()
        os.utime(path, (stat.st_atime + 2, stat.st_mtime + 2))

    assert reader_repo.load_pipeline().positive_proba == 0.9
    assert reader_repo.load_model_card()["metrics"]["roc_auc"] == 0.92


def test_order_repositories_incremental_and_daily_queries(sample_order_dict: Dict[str, Any]):
    test_engine = create_engine("sqlite:///:memory:")
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    pg_repo = PostgresOrderRepository(db_engine=test_engine, session_factory=test_session)
    mem_repo = MemoryOrderStore()

    records = [
        ("ERP-00000001", "2025-10-01"),
        ("ERP-00000002", "2025-10-02"),
        ("ERP-00000003", "2025-10-02"),
    ]
    for repo in (pg_repo, mem_repo):
        for oid, odate in records:
            payload = dict(sample_order_dict)
            payload["order_date"] = odate
            repo.save(oid, payload)

        daily = repo.get_orders_by_date(date(2025, 10, 2))
        assert [row["order_id"] for row in daily] == ["ERP-00000002", "ERP-00000003"]

        since = repo.get_orders_since(
            since_order_id="ERP-00000001",
            since_date=date(2025, 10, 2),
            limit=1,
        )
        assert [row["order_id"] for row in since] == ["ERP-00000002"]


def test_memory_order_broker_roundtrip(sample_order_dict: Dict[str, Any]):
    broker = MemoryOrderBroker()
    broker.publish_order({"order_id": "LIVE-1", **sample_order_dict})
    broker.publish_order({"order_id": "LIVE-2", **sample_order_dict})

    first_batch = broker.consume_orders(max_messages=1)
    assert [msg["order_id"] for msg in first_batch] == ["LIVE-1"]

    second_batch = broker.consume_orders(max_messages=5)
    assert [msg["order_id"] for msg in second_batch] == ["LIVE-2"]
    assert broker.consume_orders() == []


def test_rabbitmq_pika_adapters_with_mocked_connection(sample_order_dict: Dict[str, Any]):
    payload = {"order_id": "ERP-999", **sample_order_dict}
    body_bytes = json.dumps(payload).encode("utf-8")

    fake_channel = MagicMock()
    fake_channel.basic_get.side_effect = [
        (MagicMock(), MagicMock(), body_bytes),
        (None, None, None),
    ]
    fake_conn = MagicMock()
    fake_conn.is_open = True
    fake_conn.channel.return_value = fake_channel

    fake_pika = MagicMock()
    fake_pika.BlockingConnection.return_value = fake_conn

    with patch.dict(sys.modules, {"pika": fake_pika}):
        writer = RabbitMQWriter("amqp://guest:guest@localhost:5672/%2F", "live_orders")
        assert writer.write([payload]) == 1

        broker = RabbitMQOrderBroker("amqp://guest:guest@localhost:5672/%2F", "live_orders")
        broker.publish_order(payload)
        assert fake_channel.basic_publish.call_count == 2

        consumed = broker.consume_orders(max_messages=5)
        assert len(consumed) == 1
        assert consumed[0]["order_id"] == "ERP-999"


def test_postgres_order_repository_get_all_is_ordered_by_order_id(
    sample_order_dict: Dict[str, Any],
):
    test_engine = create_engine("sqlite:///:memory:")
    test_session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    repo = PostgresOrderRepository(db_engine=test_engine, session_factory=test_session)

    for oid in ("ERP-00000003", "ERP-00000001", "ERP-00000002"):
        repo.save(oid, sample_order_dict)

    ordered = [row["order_id"] for row in repo.get_all()]
    assert ordered == ["ERP-00000001", "ERP-00000002", "ERP-00000003"]


def test_file_model_repository_saves_atomically_without_tmp_leftovers(tmp_path: Path):
    repo = FileModelRepository(artifacts_dir=tmp_path)
    card = ModelEntity(
        project="eligibilite-livraison-express",
        model_version="1.0.0",
        model_type="LogisticRegression",
        task="binary classification",
        target="express_eligible",
        threshold=0.5,
        features=["distance_km"],
        metrics={"roc_auc": 0.91},
    )
    repo.save(FakePipeline(positive_proba=0.75), card)

    tmp_files = list(tmp_path.glob("*.tmp"))
    assert tmp_files == []
    assert repo.load_pipeline().positive_proba == 0.75


def test_erp_simulator_live_batches_default_to_today():
    written_batches: list[list[dict[str, object]]] = []

    class CaptureWriter:
        def write(self, orders: Sequence[dict[str, object]]) -> int:
            written_batches.append(list(orders))
            return len(orders)

        def close(self) -> None:
            return None

    config = SimulationConfig(
        batch_size=2,
        interval_seconds=0.0,
        postgres_old_history_orders=0,
        recent_history_orders=0,
        live_order_limit=4,
        advance_date_per_batch=False,
    )
    simulator = ErpSimulator(
        config=config,
        generator=OrderGenerator(),
        postgres=CaptureWriter(),
        logger=logging.getLogger("test-erp"),
    )
    with patch("erp.simulator.time.sleep"):
        simulator._write_live_stream()

    assert len(written_batches) == 2
    today = date.today()
    for batch in written_batches:
        assert all(order["order_date"] == today for order in batch)
