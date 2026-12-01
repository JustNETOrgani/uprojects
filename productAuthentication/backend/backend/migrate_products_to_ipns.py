import asyncio
import logging

from app.core.database import SessionLocal, engine, ensure_product_storage_columns
from app.models.product import Product
from app.services.product_storage_service import publish_product_snapshot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def migrate_products() -> None:
    ensure_product_storage_columns(engine)
    db = SessionLocal()
    try:
        products = db.query(Product).order_by(Product.id).all()
        for product in products:
            if product.ipns_name:
                logger.info("Product %s already has IPNS name %s", product.id, product.ipns_name)
                continue

            try:
                result = await publish_product_snapshot(product)
                db.commit()
            except Exception:
                db.rollback()
                logger.exception("Could not migrate product %s to IPFS/IPNS", product.id)
                raise

            logger.info(
                "Published product %s: IPNS=%s CID=%s",
                product.id,
                result["ipns_name"],
                result["ipfs_hash"],
            )
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(migrate_products())
