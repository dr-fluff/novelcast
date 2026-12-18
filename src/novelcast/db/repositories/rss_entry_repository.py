
from sqlalchemy import select

from novelcast.db.models import RssEntry
from novelcast.db.repositories.base import BaseRepository

RSS_ID = "id"
RSS_PROCESSED = "processed"


class RssEntryRepository(BaseRepository):
    def get_or_create(self, entry: dict) -> dict:
        with self.session() as db:
            rss = db.scalars(
                select(RssEntry).where(RssEntry.guid == entry["guid"])
            ).first()

            if rss is None:
                rss = RssEntry(
                    source=entry["source"],
                    guid=entry["guid"],
                    title=entry.get("title"),
                    link=entry.get("link"),
                    published=entry.get("published"),
                )
                db.add(rss)
                db.flush()

            return {
                RSS_ID: rss.id,
                RSS_PROCESSED: rss.processed,
            }

    def mark_processed(self, entry_id: int) -> None:
        with self.session() as db:
            row = db.get(RssEntry, entry_id)
            if row:
                row.processed = True
