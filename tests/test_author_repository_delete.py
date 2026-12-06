from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from novelcast.db.base import Base
from novelcast.db.models import Author, AuthorLink, Story, story_author
from novelcast.db.repositories.author_repository import AuthorRepository


def test_delete_author_removes_links_and_story_associations_without_deleting_stories():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    repo = AuthorRepository(Session)

    try:
        with Session() as db:
            story = Story(title="Still here")
            author = Author(name="Ada Lovelace")
            author.links.append(AuthorLink(label="Site", url="https://example.com"))
            story.authors.append(author)
            db.add(story)
            db.commit()
            story_id = story.id
            author_id = author.id

        assert repo.delete(author_id) is True

        with Session() as db:
            assert db.get(Story, story_id) is not None
            assert db.get(Author, author_id) is None
            assert db.scalar(select(func.count()).select_from(AuthorLink)) == 0
            assert db.scalar(select(func.count()).select_from(story_author)) == 0

        assert repo.delete(author_id) is False
    finally:
        engine.dispose()
