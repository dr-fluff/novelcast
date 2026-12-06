import asyncio

from novelcast.api.routes import add_story as add_story_routes
from novelcast.api.routes import stories as stories_routes
from novelcast.services import author_profile_service


def test_royalroad_profile_extracts_author_avatar_without_site_footer_links(monkeypatch):
    requested_urls = []

    async def fetch_html(_client, url):
        requested_urls.append(url)
        return """
            <a href="https://status.royalroad.com">Status</a>
            <a href="https://facebook.com/royalroadl">facebook.com</a>
            <div class="rrl-profile">
                <div class="profile-picture-container">
                    <img data-type="avatar" alt="C_Mantis"
                         src="https://www.royalroadcdn.com/public/avatars/avatar-198589.webp">
                </div>
                <div class="profile-stats"><div class="username"><h1>C_Mantis</h1></div></div>
                <div class="profile-content">
                    <table><tbody><tr><th>Bio:</th><td class="bio"></td></tr></tbody></table>
                    <a href="/profile/198589/fictions">Fictions</a>
                </div>
            </div>
        """

    monkeypatch.setattr(author_profile_service, "fetch_royalroad_html", fetch_html)

    profile = asyncio.run(
        author_profile_service.fetch_author_profile(
            "https://www.royalroad.com/profile/198589"
        )
    )

    assert profile == {
        "name": "C_Mantis",
        "bio": None,
        "picture_url": "https://www.royalroadcdn.com/public/avatars/avatar-198589.webp",
        "links": [
            {"label": "Royal Road profile", "url": "https://www.royalroad.com/profile/198589"}
        ],
    }
    assert requested_urls == ["https://www.royalroad.com/profile/198589"]


def test_patreon_profile_extracts_creator_avatar_and_ignores_site_footer_links():
    soup = author_profile_service.BeautifulSoup(
        """
        <html>
            <head>
                <meta property="og:title" content="Marvin Knight — creator">
                <meta property="og:description" content="Creator description">
            </head>
            <body>
                <img class="hashed_avatar" alt=""
                     src="https://cdn.example/another-creator.webp">
                <img class="hashed_avatar" alt="Marvin Knight"
                     src="https://c10.patreonusercontent.com/avatar-marvin.jpg">
                <img alt="creator-hero"
                     src="https://cdn.example/hero.jpg">
                <a href="https://www.patreon.com/about">About</a>
                <a href="https://support.patreon.com/help">Support</a>
                <a href="https://marvin.example/about">Author website</a>
            </body>
        </html>
        """,
        "html.parser",
    )

    profile = author_profile_service._extract_author_profile(
        soup,
        "https://www.patreon.com/cw/MarvinKnight",
        "Marvin Knight",
    )

    assert profile["picture_url"] == "https://c10.patreonusercontent.com/avatar-marvin.jpg"
    assert profile["bio"] == "Creator description"
    assert profile["links"] == [
        {"label": "Author website", "url": "https://marvin.example/about"}
    ]


def test_profile_ignores_generic_social_image_when_avatar_is_missing():
    soup = author_profile_service.BeautifulSoup(
        """
        <div class="rrl-profile">
            <h1>Author</h1>
            <meta property="og:image" content="https://cdn.example/story-cover.webp">
            <meta name="twitter:image" content="https://cdn.example/og-cover.webp">
            <img src="https://cdn.example/profile-banner.webp" alt="Profile banner">
        </div>
        """,
        "html.parser",
    )

    profile = author_profile_service._extract_author_profile(
        soup, "https://www.royalroad.com/profile/123"
    )

    assert profile["picture_url"] is None


def test_profile_ignores_royalroad_anonymous_avatar_placeholder():
    soup = author_profile_service.BeautifulSoup(
        """
        <div class="rrl-profile">
            <h1>Author</h1>
            <img data-type="avatar" src="https://www.royalroad.com/dist/img/anon.jpg">
        </div>
        """,
        "html.parser",
    )

    profile = author_profile_service._extract_author_profile(
        soup, "https://www.royalroad.com/profile/123"
    )

    assert profile["picture_url"] is None


def test_profile_uses_lazy_loaded_avatar_when_src_is_anonymous_placeholder():
    soup = author_profile_service.BeautifulSoup(
        """
        <div class="rrl-profile">
            <h1>Author</h1>
            <img data-type="avatar"
                 src="https://www.royalroad.com/dist/img/anon.jpg"
                 data-src="https://www.royalroadcdn.com/public/avatars/avatar-123.webp">
        </div>
        """,
        "html.parser",
    )

    profile = author_profile_service._extract_author_profile(
        soup, "https://www.royalroad.com/profile/123"
    )

    assert profile["picture_url"] == "https://www.royalroadcdn.com/public/avatars/avatar-123.webp"


def test_profile_uses_royalroad_onerror_avatar_when_src_is_anonymous_placeholder():
    soup = author_profile_service.BeautifulSoup(
        """
        <div class="rrl-profile">
            <h1>Kennillicious</h1>
            <div class="profile-picture-container">
                <img data-type="avatar"
                     src="https://www.royalroad.com/dist/img/anon.jpg"
                     onError="this.onerror=null; this.src='https://www.royalroadcdn.com/public/avatars/avatar-538102-AADAwaF3txc.jpg?time=1759055984'">
            </div>
        </div>
        """,
        "html.parser",
    )

    profile = author_profile_service._extract_author_profile(
        soup, "https://www.royalroad.com/profile/538102"
    )

    assert profile["name"] == "Kennillicious"
    assert (
        profile["picture_url"]
        == "https://www.royalroadcdn.com/public/avatars/avatar-538102-AADAwaF3txc.jpg?time=1759055984"
    )


def test_story_profile_lookup_uses_expected_author_when_multiple_profiles_exist():
    soup = author_profile_service.BeautifulSoup(
        """
        <a href="/profile/100">Translator</a>
        <a href="/profile/200">Correct_Author</a>
        """,
        "html.parser",
    )

    profile_url = author_profile_service._fiction_author_profile_url(
        soup,
        "https://www.royalroad.com/fiction/123",
        "Correct Author",
    )

    assert profile_url == "https://www.royalroad.com/profile/200"


def test_story_profile_lookup_handles_author_label_and_nested_profile_route():
    soup = author_profile_service.BeautifulSoup(
        """
        <a href="/profile/100">Translator</a>
        <a href="/profile/200/fictions">By Correct_Author</a>
        <a href="/profile/200/reviews">Correct Author</a>
        """,
        "html.parser",
    )

    profile_url = author_profile_service._fiction_author_profile_url(
        soup,
        "https://www.royalroad.com/fiction/123",
        "Correct Author",
    )

    assert profile_url == "https://www.royalroad.com/profile/200"


def test_story_profile_lookup_does_not_guess_between_profiles_without_name_match():
    soup = author_profile_service.BeautifulSoup(
        """
        <a href="/profile/100">Translator</a>
        <a href="/profile/200">Editor</a>
        """,
        "html.parser",
    )

    profile_url = author_profile_service._fiction_author_profile_url(
        soup,
        "https://www.royalroad.com/fiction/123",
        "Story Author",
    )

    assert profile_url is None


def test_profile_fetch_prefers_saved_author_profile_url(monkeypatch):
    requested_urls = []

    async def fetch_html(_client, url):
        requested_urls.append(url)
        return """
            <div class="rrl-profile">
                <div class="profile-picture-container">
                    <img data-type="avatar" src="/avatar.webp">
                </div>
                <h1>C_Mantis</h1>
                <td class="bio">Author bio</td>
            </div>
        """

    class StoriesStub:
        def get_author(self, _author_id):
            return {
                "links": [
                    {
                        "label": "Royal Road profile",
                        "url": "https://www.royalroad.com/profile/198589",
                    }
                ],
                "stories": [
                    {
                        "source_url": "https://www.royalroad.com/fiction/40920",
                    }
                ],
            }

    monkeypatch.setattr(author_profile_service, "fetch_royalroad_html", fetch_html)

    result = asyncio.run(
        stories_routes.fetch_author_profile(
            9,
            stories_routes.AuthorPictureFetch(),
            StoriesStub(),
        )
    )

    assert result["profile"]["picture_url"] == "https://www.royalroad.com/avatar.webp"
    assert requested_urls == ["https://www.royalroad.com/profile/198589"]


def test_author_profile_import_persists_missing_fields_without_overwriting_existing(monkeypatch):
    class StoriesStub:
        updated_author = None

        def get_author(self, _author_id):
            return {
                "name": "C Mantis",
                "bio": "Existing bio",
                "picture_path": None,
                "links": [{"label": "Personal site", "url": "https://author.example"}],
                "stories": [],
            }

        def update_author(self, author_id, **kwargs):
            self.updated_author = (author_id, kwargs)
            return {"id": author_id, **kwargs}

    async def fetch_profile(_source_url, _expected_author_name=None):
        return {
            "name": "C_Mantis",
            "bio": "Fetched bio",
            "picture_url": "https://cdn.example/avatar.webp",
            "links": [
                {"label": "Royal Road profile", "url": "https://www.royalroad.com/profile/198589"},
                {"label": "Personal site", "url": "https://author.example"},
            ],
        }

    stories = StoriesStub()
    monkeypatch.setattr(stories_routes, "scrape_author_profile", fetch_profile)

    result = asyncio.run(
        stories_routes.import_author_profile(
            9,
            stories_routes.AuthorPictureFetch(source_url="https://www.royalroad.com/profile/198589"),
            stories,
        )
    )

    assert result["status"] == "ok"
    assert stories.updated_author == (
        9,
        {
            "name": "C Mantis",
            "bio": "Existing bio",
            "picture_path": "https://cdn.example/avatar.webp",
            "links": [
                {"label": "Personal site", "url": "https://author.example"},
                {"label": "Royal Road profile", "url": "https://www.royalroad.com/profile/198589"},
            ],
        },
    )


def test_adding_story_auto_imports_profile_for_new_author(monkeypatch):
    class JobStub:
        updates = []

        async def update(self, message, progress=None):
            self.updates.append((message, progress))

    class StoriesStub:
        updated_author = None

        def get_story_authors(self, _story_id):
            return [
                {
                    "id": 9,
                    "name": "C Mantis",
                    "bio": None,
                    "picture_path": None,
                    "links": [{"label": "Personal site", "url": "https://author.example"}],
                }
            ]

        def update_author(self, author_id, **kwargs):
            self.updated_author = (author_id, kwargs)
            return {"id": author_id, **kwargs}

    async def fetch_profile(source_url, _expected_author_name=None):
        assert source_url == "https://www.royalroad.com/fiction/40920"
        return {
            "name": "C_Mantis",
            "bio": None,
            "picture_url": "https://cdn.example/avatar.webp",
            "links": [{"label": "Royal Road profile", "url": "https://www.royalroad.com/profile/198589"}],
        }

    monkeypatch.setattr(add_story_routes, "fetch_author_profile", fetch_profile)
    job = JobStub()
    stories = StoriesStub()

    asyncio.run(
        add_story_routes._auto_fetch_new_author_profile(
            job,
            12,
            "https://www.royalroad.com/fiction/40920",
            stories,
        )
    )

    assert stories.updated_author == (
        9,
        {
            "name": "C Mantis",
            "bio": None,
            "picture_path": "https://cdn.example/avatar.webp",
            "links": [
                {"label": "Personal site", "url": "https://author.example"},
                {"label": "Royal Road profile", "url": "https://www.royalroad.com/profile/198589"},
            ],
        },
    )
    assert job.updates[-1] == ("Added story and fetched profile information for C Mantis.", 100)
