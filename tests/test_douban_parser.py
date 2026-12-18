import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import requests


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import douban


class FakeResponse:
    def __init__(self, content, status_error=None, status_code=200):
        self.content = content.encode("utf-8")
        self.status_error = status_error
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_error:
            raise self.status_error


class FakeNotionHelper:
    category_database_id = "category"
    actor_database_id = "actor"
    director_database_id = "director"
    movie_database_id = "movie"

    def get_relation_id(self, name, database_id, icon):
        return f"{database_id}:{name}"


class MovieParserTests(unittest.TestCase):
    def setUp(self):
        self.notion_helper = FakeNotionHelper()
        self.notion_helper_original = getattr(douban, "notion_helper", None)
        douban.notion_helper = self.notion_helper

    def tearDown(self):
        if self.notion_helper_original is None:
            del douban.notion_helper
        else:
            douban.notion_helper = self.notion_helper_original

    def test_parse_movie_uses_fallbacks_when_microformat_is_missing(self):
        html = """
        <html>
          <head><title>需要验证 - 豆瓣</title></head>
          <body><h1>页面提示</h1></body>
        </html>
        """
        subject = {
            "title": "Fallback Movie",
            "pic": {"large": "https://img.example/fallback.jpg"},
        }

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(html),
        ) as request:
            movie = douban.parse_movie(
                "https://movie.douban.com/subject/38372934/",
                fallback_subject=subject,
            )

        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["timeout"], 30)
        self.assertEqual(movie["电影名"], "Fallback Movie")
        self.assertEqual(movie["海报"], "https://img.example/fallback.jpg")
        self.assertEqual(movie["分类"], [])
        self.assertIsNone(movie["上映年份"])

    def test_parse_movie_handles_changed_info_markup(self):
        html = """
        <html>
          <body>
            <span property="v:itemreviewed">Example Movie</span>
            <span class="year">(2024)</span>
            <div id="mainpic"><img data-original="https://img.example/movie.jpg"></div>
            <div id="info">
              <a property="v:genre">剧情</a>
              <span rel="v:directedBy">导演甲</span>
              <span rel="v:starring">演员甲</span>
              <span property="v:initialReleaseDate">2024-05-03(中国大陆)</span>
              <span property="v:runtime">120分钟</span>
              <span class="pl">制片国家/地区:</span> <a>中国大陆</a> / <a>中国香港</a><br>
              <span class="pl">语言:</span> 汉语普通话 / 粤语<br>
              <span class="pl">又名:</span> Example / Another Name<br>
              <span class="pl">单集片长:</span> 45分钟<br>
              <span class="pl">集数:</span> 12集<br>
            </div>
          </body>
        </html>
        """

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(html),
        ):
            movie = douban.parse_movie("https://movie.douban.com/subject/1/")

        self.assertEqual(movie["电影名"], "Example Movie")
        self.assertEqual(movie["上映年份"], "2024")
        self.assertEqual(movie["制片地区"], ["中国大陆", "中国香港"])
        self.assertEqual(movie["语言"], ["汉语普通话", "粤语"])
        self.assertEqual(movie["又名"], "Example / Another Name")
        self.assertEqual(movie["片长时间"], "45分钟")
        self.assertEqual(movie["集数"], 12)
        self.assertEqual(movie["上映日期"], "2024-05-03")
        self.assertEqual(movie["海报"], "https://img.example/movie.jpg")
        self.assertEqual(movie["分类"], ["category:剧情"])
        self.assertEqual(movie["导演"], ["director:导演甲"])
        self.assertEqual(movie["演员"], ["actor:演员甲"])

    def test_insert_movie_falls_back_when_page_fetch_fails(self):
        created = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return []

            def get_date_relation(self, properties, date):
                return None

            def create_page(self, parent, properties, icon):
                created.append(properties)

        douban.notion_helper = BatchNotionHelper()
        douban.douban_name = "test-user"
        douban.unknown_dict = {}

        subjects = {
            "mark": [
                {
                    "subject": {
                        "title": "Broken Movie",
                        "url": "https://movie.douban.com/subject/broken/",
                        "pic": {"large": "https://img.example/broken.jpg"},
                        "genres": ["剧情"],
                        "actors": [{"name": "演员甲"}, {"name": "演员乙 / 演员丙"}],
                        "directors": [{"name": "导演甲"}],
                        "year": "2025",
                        "type": "电影",
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "mark",
                },
                {
                    "subject": {
                        "title": "Good Movie",
                        "url": "https://movie.douban.com/subject/good/",
                        "type": "电影",
                    },
                    "create_time": "2026-01-02T12:00:00Z",
                    "status": "mark",
                },
            ],
            "doing": [],
            "done": [],
        }

        def fake_fetch_subjects(user, type_, status):
            return subjects[status]

        good_movie = {
            "电影名": "Good Movie",
            "上映年份": "2025",
            "制片地区": [],
            "分类": [],
            "语言": [],
            "又名": "",
            "上映日期": None,
            "片长时间": None,
            "集数": None,
            "演员": [],
            "导演": [],
            "海报": "https://img.example/good.jpg",
        }

        with patch.object(douban, "fetch_subjects", side_effect=fake_fetch_subjects):
            with patch.object(
                douban,
                "parse_movie",
                side_effect=[
                    requests.HTTPError(
                        "403 Client Error",
                        response=FakeResponse("", status_code=403),
                    ),
                    good_movie,
                ],
            ) as parse_movie:
                douban.insert_movie()

        self.assertEqual(parse_movie.call_count, 2)
        self.assertEqual(len(created), 2)
        broken = created[0]
        self.assertEqual(
            broken["电影名"]["title"][0]["text"]["content"], "Broken Movie"
        )
        self.assertEqual(broken["上映年份"]["select"]["name"], "2025")
        self.assertEqual(broken["分类"]["relation"], [{"id": "category:剧情"}])
        self.assertEqual(
            broken["演员"]["relation"],
            [
                {"id": "actor:演员甲"},
                {"id": "actor:演员乙"},
                {"id": "actor:演员丙"},
            ],
        )
        self.assertEqual(
            broken["导演"]["relation"], [{"id": "director:导演甲"}]
        )
        self.assertEqual(
            broken["海报"]["files"][0]["external"]["url"],
            "https://img.example/broken.jpg",
        )
        self.assertEqual(
            created[1]["电影名"]["title"][0]["text"]["content"], "Good Movie"
        )

    def test_insert_movie_does_not_fetch_page_for_existing_movie(self):
        updated = []
        existing_link = "https://movie.douban.com/subject/existing/"
        unchanged_link = "https://movie.douban.com/subject/unchanged/"

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [
                    {
                        "id": "page-1",
                        "properties": {
                            "豆瓣链接": {"type": "url", "url": existing_link},
                            "短评": {"type": "rich_text", "rich_text": []},
                            "状态": {
                                "type": "status",
                                "status": {"name": "想看"},
                            },
                            "观影日期": {
                                "type": "date",
                                "date": {
                                    "start": "2026-01-01T20:00:00.000",
                                    "time_zone": "Asia/Shanghai",
                                },
                            },
                            "评分": {"type": "select", "select": None},
                        },
                    },
                    {
                        "id": "page-2",
                        "properties": {
                            "豆瓣链接": {"type": "url", "url": unchanged_link},
                            "短评": {
                                "type": "rich_text",
                                "rich_text": [{"plain_text": "好"}],
                            },
                            "状态": {
                                "type": "status",
                                "status": {"name": "看过"},
                            },
                            "观影日期": {
                                "type": "date",
                                "date": {
                                    "start": "2026-01-01T20:00:00.000",
                                    "time_zone": "Asia/Shanghai",
                                },
                            },
                            "评分": {
                                "type": "select",
                                "select": {"name": douban.rating[5]},
                            },
                        },
                    },
                ]

            def get_date_relation(self, properties, date):
                return None

            def update_page(self, page_id, properties):
                updated.append((page_id, properties))

        douban.notion_helper = BatchNotionHelper()
        douban.douban_name = "test-user"
        douban.unknown_dict = {}

        subjects = {
            "mark": [
                {
                    "subject": {
                        "title": "Existing Movie",
                        "url": existing_link,
                        "type": "电影",
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "done",
                    "rating": {"value": 5},
                },
                {
                    "subject": {
                        "title": "Unchanged Movie",
                        "url": unchanged_link,
                        "type": "电影",
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "done",
                    "rating": {"value": 5},
                    "comment": "好",
                },
            ],
            "doing": [],
            "done": [],
        }

        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ):
            with patch.object(
                douban,
                "parse_movie",
                side_effect=AssertionError("existing movie should not fetch page"),
            ):
                douban.insert_movie()

        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0][0], "page-1")
        self.assertEqual(updated[0][1]["状态"], {"status": {"name": "看过"}})
        self.assertEqual(
            updated[0][1]["评分"], {"select": {"name": douban.rating[5]}}
        )

    def test_insert_movie_uses_api_fallback_after_consecutive_403s(self):
        created = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return []

            def get_date_relation(self, properties, date):
                return None

            def create_page(self, parent, properties, icon):
                created.append(properties)

        douban.notion_helper = BatchNotionHelper()
        douban.douban_name = "test-user"
        douban.unknown_dict = {}
        results = [
            {
                "subject": {
                    "title": f"Movie {index}",
                    "url": f"https://movie.douban.com/subject/{index}/",
                    "pic": {"large": f"https://img.example/{index}.jpg"},
                    "genres": ["剧情"],
                    "type": "电影",
                },
                "create_time": "2026-01-01T12:00:00Z",
                "status": "mark",
            }
            for index in range(7)
        ]
        forbidden = requests.HTTPError(
            "403 Client Error",
            response=FakeResponse("", status_code=403),
        )

        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: results if status == "mark" else [],
        ):
            with patch.object(
                douban,
                "parse_movie",
                side_effect=[forbidden] * 5,
            ) as parse_movie:
                douban.insert_movie()

        self.assertEqual(parse_movie.call_count, 5)
        self.assertEqual(len(created), 7)
        for index, properties in enumerate(created):
            self.assertEqual(
                properties["电影名"]["title"][0]["text"]["content"],
                f"Movie {index}",
            )

    def test_fallback_movie_info_uses_subject_metadata(self):
        movie = douban._fallback_movie_info(
            {
                "title": "Fallback Movie",
                "year": "(2024)",
                "pic": {"normal": "https://img.example/normal.jpg"},
                "genres": ["剧情", "动画"],
                "actors": [
                    {"name": "演员甲"},
                    "演员乙 / 演员丙",
                ],
                "directors": [{"name": "导演甲"}],
            }
        )

        self.assertEqual(movie["电影名"], "Fallback Movie")
        self.assertEqual(movie["上映年份"], "2024")
        self.assertEqual(movie["海报"], "https://img.example/normal.jpg")
        self.assertEqual(movie["分类"], ["category:剧情", "category:动画"])
        self.assertEqual(
            movie["演员"],
            ["actor:演员甲", "actor:演员乙", "actor:演员丙"],
        )
        self.assertEqual(movie["导演"], ["director:导演甲"])


if __name__ == "__main__":
    unittest.main()
