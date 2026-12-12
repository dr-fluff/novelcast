import asyncio

from novelcast.services.scrapers import royalroad


def test_fiction_detail_prefers_story_cover_metadata_over_thumbnail(monkeypatch):
    async def fetch_html(_client, _url):
        return """
            <html>
                <head>
                    <meta property="og:image" content="https://cdn.example/story-cover.jpg">
                </head>
                <body>
                    <h1 class="fiction-title">Example Story</h1>
                    <img class="thumbnail" src="https://cdn.example/placeholder-with-dimensions.png">
                </body>
            </html>
        """

    monkeypatch.setattr(royalroad, "fetch_royalroad_html", fetch_html)

    result = asyncio.run(royalroad.scrape_fiction_detail(None, "https://www.royalroad.com/fiction/123"))

    assert result.cover_url == "https://cdn.example/story-cover.jpg"


def test_fiction_detail_uses_cover_image_when_metadata_is_missing(monkeypatch):
    async def fetch_html(_client, _url):
        return """
            <html>
                <body>
                    <h1 class="fiction-title">Example Story</h1>
                    <img class="thumbnail" src="https://cdn.example/placeholder.png">
                    <div class="cover-art">
                        <img src="/covers/story-cover.jpg">
                    </div>
                </body>
            </html>
        """

    monkeypatch.setattr(royalroad, "fetch_royalroad_html", fetch_html)

    result = asyncio.run(royalroad.scrape_fiction_detail(None, "https://www.royalroad.com/fiction/123"))

    assert result.cover_url == "/covers/story-cover.jpg"
