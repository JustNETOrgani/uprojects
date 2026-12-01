from sqlalchemy import Boolean, Float, JSON, String, create_engine, inspect
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings

connect_args = (
    {"check_same_thread": False}
    if settings.DATABASE_URL.startswith("sqlite")
    else {}
)
engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    pool_recycle=300,
    echo=settings.DEBUG,
)

# session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def ensure_product_storage_columns(db_engine: Engine = engine) -> None:
    columns_to_add = {
        "ipfs_hash": "ix_products_ipfs_hash",
        "ipfs_url": None,
        "ipns_name": "ix_products_ipns_name",
        "swarm_hash": "ix_products_swarm_hash",
        "swarm_url": None,
    }

    with db_engine.begin() as connection:
        existing_columns = {
            column["name"] for column in inspect(connection).get_columns("products")
        }

        for column_name, index_name in columns_to_add.items():
            if column_name not in existing_columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE products ADD COLUMN {column_name} VARCHAR"
                )

            if index_name:
                connection.exec_driver_sql(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} "
                    f"ON products ({column_name})"
                )


def ensure_verification_analysis_columns(db_engine: Engine = engine) -> None:
    columns_to_add = {
        "detection_reasons": JSON(),
        "confidence_score": Float(),
        "risk_level": String(),
        "blockchain_verified": Boolean(),
    }

    with db_engine.begin() as connection:
        inspector = inspect(connection)
        if "verifications" not in inspector.get_table_names():
            raise RuntimeError(
                "The verifications table must exist before its analysis columns "
                "can be migrated."
            )

        existing_columns = {
            column["name"] for column in inspector.get_columns("verifications")
        }
        for column_name, column_type in columns_to_add.items():
            if column_name not in existing_columns:
                sql_type = column_type.compile(dialect=db_engine.dialect)
                connection.exec_driver_sql(
                    f"ALTER TABLE verifications ADD COLUMN {column_name} {sql_type}"
                )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
