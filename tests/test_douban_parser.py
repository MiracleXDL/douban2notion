import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import requests


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import douban


class FakeResponse:
    def __init__(
        self, content="", status_error=None, status_code=200, json_data=None
    ):
        self.content = content.encode("utf-8")
        self.status_error = status_error
        self.status_code = status_code
        self._json_data = json_data

    def raise_for_status(self):
        if self.status_error:
            raise self.status_error

    def json(self):
        if self._json_data is not None:
            return self._json_data
        raise ValueError("response has no JSON")


class FakeNotionHelper:
    category_database_id = "category"
    actor_database_id = "actor"
    director_database_id = "director"
    author_database_id = "author"
    movie_database_id = "movie"
    book_database_id = "book"

    def get_relation_id(self, name, database_id, icon):
        return f"{database_id}:{name}"


def make_existing_book_page(link, status="想读", year="2006"):
    return {
        "id": "page-book",
        "properties": {
            "豆瓣链接": {"type": "url", "url": link},
            "短评": {"type": "rich_text", "rich_text": []},
            "状态": {"type": "status", "status": {"name": status}},
            "日期": {
                "type": "date",
                "date": {
                    "start": "2026-01-01T20:00:00.000",
                    "time_zone": "Asia/Shanghai",
                },
            },
            "评分": {"type": "select", "select": None},
            "书籍名": {
                "type": "title",
                "title": [{"plain_text": "家庭收纳1000例"}],
            },
            "出版年份": {
                "type": "select",
                "select": {"name": year} if year else None,
            },
            "作者": {
                "type": "relation",
                "relation": [{"id": "author:作者甲"}],
            },
            "出版社": {
                "type": "multi_select",
                "multi_select": [{"name": "出版社甲"}],
            },
            "海报": {
                "type": "files",
                "files": [
                    {
                        "type": "external",
                        "external": {"url": "https://img.example/cover.jpg"},
                    }
                ],
            },
            "ISBN": {
                "type": "rich_text",
                "rich_text": [{"plain_text": "9787538432855"}],
            },
        },
    }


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

    def test_parse_movie_api_maps_mobile_payload(self):
        payload = {
            "title": "女王的教室",
            "year": "2005",
            "genres": ["剧情"],
            "countries": ["日本"],
            "languages": ["日语"],
            "aka": ["Jo'ô no kyôshitsu", "The Queen's Classroom"],
            "pubdate": ["2005-07-02(日本)"],
            "durations": ["54分钟"],
            "episodes_count": 11,
            "directors": [{"name": "大塚恭司"}],
            "actors": [{"name": "天海祐希"}],
            "pic": {"large": "https://img.example/queen.jpg"},
        }

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(json_data=payload),
        ) as request:
            movie = douban.parse_movie_api("1465654")

        request.assert_called_once()
        self.assertEqual(
            request.call_args.args[0],
            "https://m.douban.com/rexxar/api/v2/movie/1465654",
        )
        self.assertEqual(request.call_args.kwargs["timeout"], 30)
        self.assertEqual(
            request.call_args.kwargs["headers"]["Referer"],
            "https://m.douban.com/movie/subject/1465654/",
        )
        self.assertEqual(movie["电影名"], "女王的教室")
        self.assertEqual(movie["上映年份"], "2005")
        self.assertEqual(movie["制片地区"], ["日本"])
        self.assertEqual(movie["语言"], ["日语"])
        self.assertEqual(
            movie["又名"], "Jo'ô no kyôshitsu / The Queen's Classroom"
        )
        self.assertEqual(movie["分类"], ["category:剧情"])
        self.assertEqual(movie["上映日期"], "2005-07-02")
        self.assertEqual(movie["片长时间"], "54分钟")
        self.assertEqual(movie["集数"], 11)
        self.assertEqual(movie["演员"], ["actor:天海祐希"])
        self.assertEqual(movie["导演"], ["director:大塚恭司"])
        self.assertEqual(movie["海报"], "https://img.example/queen.jpg")

    def test_parse_movie_frodo_api_uses_wechat_endpoint(self):
        payload = {
            "title": "女王的教室",
            "year": "2005",
            "genres": ["剧情"],
            "countries": ["日本"],
            "languages": ["日语"],
            "aka": ["Jo'ô no kyôshitsu", "The Queen's Classroom"],
            "pubdate": ["2005-07-02(日本)"],
            "durations": ["54分钟"],
            "episodes_count": 11,
            "directors": [{"name": "大塚恭司"}],
            "actors": [{"name": "天海祐希"}],
            "pic": {"large": "https://img.example/queen.jpg"},
        }

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(json_data=payload),
        ) as request:
            movie = douban.parse_movie_frodo_api("1465654")

        request.assert_called_once()
        self.assertEqual(
            request.call_args.args[0],
            f"https://{douban.DOUBAN_API_HOST}/api/v2/movie/1465654",
        )
        self.assertEqual(
            request.call_args.kwargs["params"],
            {"apiKey": douban.DOUBAN_API_KEY},
        )
        self.assertEqual(request.call_args.kwargs["headers"], douban.headers)
        self.assertEqual(movie["又名"], "Jo'ô no kyôshitsu / The Queen's Classroom")
        self.assertEqual(movie["制片地区"], ["日本"])
        self.assertEqual(movie["语言"], ["日语"])

    def test_parse_movie_api_omits_zero_episode_count(self):
        payload = {
            "title": "肖申克的救赎",
            "year": "1994",
            "genres": ["剧情"],
            "countries": ["美国"],
            "languages": ["英语"],
            "episodes_count": 0,
        }
        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(json_data=payload),
        ):
            movie = douban.parse_movie_api("1292052")
        self.assertIsNone(movie["集数"])

    def test_insert_movie_uses_api_metadata_for_new_movie(self):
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
                        "title": "女王的教室",
                        "url": "https://movie.douban.com/subject/1465654/",
                        "pic": {"large": "https://img.example/queen.jpg"},
                        "type": "电视剧",
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "mark",
                }
            ],
            "doing": [],
            "done": [],
        }

        api_movie = {
            "电影名": "女王的教室",
            "上映年份": "2005",
            "制片地区": ["日本"],
            "分类": ["category:剧情"],
            "语言": ["日语"],
            "又名": "Jo'ô no kyôshitsu / The Queen's Classroom",
            "上映日期": "2005-07-02",
            "片长时间": "54分钟",
            "集数": 11,
            "演员": ["actor:天海祐希"],
            "导演": ["director:大塚恭司"],
            "海报": "https://img.example/queen.jpg",
        }

        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ):
            with patch.object(
                douban,
                "parse_movie_frodo_api",
                return_value=api_movie,
            ) as parse_movie_frodo_api:
                with patch.object(
                    douban,
                    "parse_movie_api",
                    side_effect=AssertionError("frodo API should be used first"),
                ), patch.object(
                    douban,
                    "parse_movie",
                    side_effect=AssertionError("API metadata should be used first"),
                ):
                    douban.insert_movie()

        self.assertEqual(parse_movie_frodo_api.call_count, 1)
        self.assertEqual(len(created), 1)
        movie = created[0]
        self.assertEqual(
            movie["电影名"]["title"][0]["text"]["content"], "女王的教室"
        )
        self.assertEqual(
            movie["又名"]["rich_text"][0]["text"]["content"],
            "Jo'ô no kyôshitsu / The Queen's Classroom",
        )
        self.assertEqual(movie["上映年份"]["select"]["name"], "2005")
        self.assertEqual(movie["分类"]["relation"], [{"id": "category:剧情"}])
        self.assertEqual(
            movie["制片地区"]["multi_select"], [{"name": "日本"}]
        )
        self.assertEqual(movie["语言"]["multi_select"], [{"name": "日语"}])
        self.assertEqual(movie["集数"]["number"], 11)
        self.assertEqual(
            movie["上映日期"]["date"]["start"], "2005-07-02"
        )
        self.assertEqual(
            movie["演员"]["relation"], [{"id": "actor:天海祐希"}]
        )
        self.assertEqual(
            movie["导演"]["relation"], [{"id": "director:大塚恭司"}]
        )
        self.assertEqual(
            movie["海报"]["files"][0]["external"]["url"],
            "https://img.example/queen.jpg",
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
                            "又名": {
                                "type": "rich_text",
                                "rich_text": [{"plain_text": "Existing Alias"}],
                            },
                            "上映年份": {
                                "type": "select",
                                "select": {"name": "2025"},
                            },
                            "分类": {
                                "type": "relation",
                                "relation": [{"id": "category:剧情"}],
                            },
                            "制片地区": {
                                "type": "multi_select",
                                "multi_select": [{"name": "美国"}],
                            },
                            "语言": {
                                "type": "multi_select",
                                "multi_select": [{"name": "英语"}],
                            },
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
                            "又名": {
                                "type": "rich_text",
                                "rich_text": [{"plain_text": "Unchanged Alias"}],
                            },
                            "上映年份": {
                                "type": "select",
                                "select": {"name": "2025"},
                            },
                            "分类": {
                                "type": "relation",
                                "relation": [{"id": "category:剧情"}],
                            },
                            "制片地区": {
                                "type": "multi_select",
                                "multi_select": [{"name": "美国"}],
                            },
                            "语言": {
                                "type": "multi_select",
                                "multi_select": [{"name": "英语"}],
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
                "parse_movie_frodo_api",
                side_effect=AssertionError("existing movie should not fetch API"),
            ):
                with patch.object(
                    douban,
                    "parse_movie_api",
                    side_effect=AssertionError(
                        "existing movie should not fetch API"
                    ),
                ):
                    with patch.object(
                        douban,
                        "parse_movie",
                        side_effect=AssertionError(
                            "existing movie should not fetch page"
                        ),
                    ):
                        douban.insert_movie()

        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0][0], "page-1")
        self.assertEqual(updated[0][1]["状态"], {"status": {"name": "看过"}})
        self.assertEqual(
            updated[0][1]["评分"], {"select": {"name": douban.rating[5]}}
        )

    def test_insert_movie_backfills_existing_movie_metadata(self):
        updated = []
        link = "https://movie.douban.com/subject/1465654/"

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [
                    {
                        "id": "page-backfill",
                        "properties": {
                            "豆瓣链接": {"type": "url", "url": link},
                            "短评": {"type": "rich_text", "rich_text": []},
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
                            "又名": {"type": "rich_text", "rich_text": []},
                            "上映年份": {"type": "select", "select": None},
                            "分类": {"type": "relation", "relation": []},
                            "制片地区": {
                                "type": "multi_select",
                                "multi_select": [],
                            },
                            "语言": {
                                "type": "multi_select",
                                "multi_select": [],
                            },
                        },
                    }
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
                        "title": "女王的教室",
                        "url": link,
                        "type": "电视剧",
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "done",
                    "rating": {"value": 5},
                }
            ],
            "doing": [],
            "done": [],
        }
        api_movie = {
            "电影名": "女王的教室",
            "上映年份": "2005",
            "制片地区": ["日本"],
            "分类": ["category:剧情"],
            "语言": ["日语"],
            "又名": "Jo'ô no kyôshitsu / The Queen's Classroom",
            "上映日期": "2005-07-02",
            "片长时间": "54分钟",
            "集数": 11,
            "演员": ["actor:天海祐希"],
            "导演": ["director:大塚恭司"],
            "海报": "https://img.example/queen.jpg",
        }

        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ):
            with patch.object(
                douban,
                "parse_movie_frodo_api",
                return_value=api_movie,
            ) as parse_movie_frodo_api:
                with patch.object(
                    douban,
                    "parse_movie_api",
                    side_effect=AssertionError("frodo API should be used first"),
                ), patch.object(
                    douban,
                    "parse_movie",
                    side_effect=AssertionError("API should be used first"),
                ):
                    douban.insert_movie()

        self.assertEqual(parse_movie_frodo_api.call_count, 1)
        self.assertEqual(len(updated), 1)
        page_id, properties = updated[0]
        self.assertEqual(page_id, "page-backfill")
        self.assertEqual(
            properties["又名"]["rich_text"][0]["text"]["content"],
            "Jo'ô no kyôshitsu / The Queen's Classroom",
        )
        self.assertEqual(properties["上映年份"]["select"]["name"], "2005")
        self.assertEqual(
            properties["分类"]["relation"], [{"id": "category:剧情"}]
        )
        self.assertEqual(
            properties["制片地区"]["multi_select"], [{"name": "日本"}]
        )
        self.assertEqual(
            properties["语言"]["multi_select"], [{"name": "日语"}]
        )

    def test_insert_movie_backfills_notion_only_movie_metadata(self):
        updated = []
        link = "https://movie.douban.com/subject/1465654/"

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [
                    {
                        "id": "page-history",
                        "properties": {
                            "豆瓣链接": {"type": "url", "url": link},
                            "短评": {"type": "rich_text", "rich_text": []},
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
                                "select": {"name": douban.rating[4]},
                            },
                            "上映年份": {
                                "type": "select",
                                "select": {"name": "1999"},
                            },
                            "语言": {
                                "type": "multi_select",
                                "multi_select": [{"name": "英语"}],
                            },
                            "又名": {"type": "rich_text", "rich_text": []},
                            "分类": {"type": "relation", "relation": []},
                            "制片地区": {
                                "type": "multi_select",
                                "multi_select": [],
                            },
                        },
                    }
                ]

            def get_date_relation(self, properties, date):
                raise AssertionError("historical backfill should keep date relation")

            def update_page(self, page_id, properties):
                updated.append((page_id, properties))

        douban.notion_helper = BatchNotionHelper()
        douban.douban_name = "test-user"
        douban.unknown_dict = {}
        api_movie = {
            "电影名": "女王的教室",
            "上映年份": "2005",
            "制片地区": ["日本"],
            "分类": ["category:剧情"],
            "语言": ["日语"],
            "又名": "Jo'ô no kyôshitsu / The Queen's Classroom",
            "上映日期": "2005-07-02",
            "片长时间": "54分钟",
            "集数": 11,
            "演员": ["actor:天海祐希"],
            "导演": ["director:大塚恭司"],
            "海报": "https://img.example/queen.jpg",
        }
        output = StringIO()

        with patch.object(douban, "fetch_subjects", return_value=[]):
            with patch.object(
                douban,
                "parse_movie_frodo_api",
                return_value=api_movie,
            ) as parse_movie_frodo_api, redirect_stdout(output):
                douban.insert_movie()

        parse_movie_frodo_api.assert_called_once_with(
            "1465654", fallback_subject={}
        )
        self.assertEqual(len(updated), 1)
        page_id, properties = updated[0]
        self.assertEqual(page_id, "page-history")
        self.assertNotIn("上映年份", properties)
        self.assertNotIn("语言", properties)
        self.assertNotIn("状态", properties)
        self.assertNotIn("评分", properties)
        self.assertNotIn("观影日期", properties)
        self.assertEqual(
            properties["又名"]["rich_text"][0]["text"]["content"],
            "Jo'ô no kyôshitsu / The Queen's Classroom",
        )
        self.assertEqual(
            properties["分类"]["relation"], [{"id": "category:剧情"}]
        )
        self.assertEqual(
            properties["制片地区"]["multi_select"], [{"name": "日本"}]
        )
        self.assertIn("其中历史补全 1 条", output.getvalue())

    def test_fetch_movie_metadata_uses_abstract_when_api_and_page_fail(self):
        subject = {
            "title": "女王的教室",
            "pic": {"large": "https://img.example/queen.jpg"},
            "genres": ["剧情"],
            "actors": [{"name": "天海祐希"}],
            "directors": [{"name": "大塚恭司"}],
            "year": "2005",
        }
        abstract_movie = {
            "电影名": "女王的教室",
            "上映年份": "2005",
            "制片地区": ["日本"],
            "分类": ["category:剧情"],
            "语言": [],
            "又名": "",
            "上映日期": None,
            "片长时间": "54分钟",
            "集数": 11,
            "演员": ["actor:天海祐希"],
            "导演": [],
            "海报": None,
        }
        state = {
            "frodo_failures": 0,
            "frodo_disabled": False,
            "api_failures": 0,
            "api_disabled": False,
            "page_failures": 0,
            "page_disabled": False,
            "abstract_failures": 0,
            "abstract_disabled": False,
        }
        forbidden = requests.HTTPError(
            "403 Client Error",
            response=FakeResponse("", status_code=403),
        )

        with patch.object(
            douban, "parse_movie_frodo_api", side_effect=forbidden
        ), patch.object(
            douban, "parse_movie_api", side_effect=forbidden
        ), patch.object(
            douban, "parse_movie", side_effect=forbidden
        ), patch.object(
            douban,
            "parse_movie_abstract",
            return_value=abstract_movie,
        ):
            info, source = douban._fetch_movie_metadata(
                "https://movie.douban.com/subject/1465654/",
                subject,
                state,
            )

        self.assertEqual(source, "abstract")
        self.assertEqual(info["制片地区"], ["日本"])
        self.assertEqual(info["片长时间"], "54分钟")
        self.assertEqual(info["集数"], 11)
        self.assertEqual(info["海报"], "https://img.example/queen.jpg")
        self.assertEqual(info["导演"], ["director:大塚恭司"])

    def test_insert_movie_uses_subject_fallback_after_endpoint_failures(self):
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
                    "year": "2025",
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
                "parse_movie_frodo_api",
                side_effect=[forbidden] * 5,
            ) as parse_movie_frodo_api, patch.object(
                douban,
                "parse_movie_api",
                side_effect=[forbidden] * 5,
            ) as parse_movie_api, patch.object(
                douban,
                "parse_movie",
                side_effect=[forbidden] * 5,
            ) as parse_movie, patch.object(
                douban,
                "parse_movie_abstract",
                side_effect=[forbidden] * 5,
            ) as parse_movie_abstract:
                douban.insert_movie()

        self.assertEqual(parse_movie_frodo_api.call_count, 5)
        self.assertEqual(parse_movie_api.call_count, 5)
        self.assertEqual(parse_movie.call_count, 5)
        self.assertEqual(parse_movie_abstract.call_count, 5)
        self.assertEqual(len(created), 7)
        for index, properties in enumerate(created):
            self.assertEqual(
                properties["电影名"]["title"][0]["text"]["content"],
                f"Movie {index}",
            )
            self.assertEqual(properties["上映年份"]["select"]["name"], "2025")
            self.assertEqual(
                properties["分类"]["relation"], [{"id": "category:剧情"}]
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


class BookParserTests(unittest.TestCase):
    def setUp(self):
        self.notion_helper = FakeNotionHelper()
        self.notion_helper_original = getattr(douban, "notion_helper", None)
        douban.notion_helper = self.notion_helper
        douban.douban_name = "test-user"
        douban.unknown_dict = {}

    def tearDown(self):
        if self.notion_helper_original is None:
            del douban.notion_helper
        else:
            douban.notion_helper = self.notion_helper_original

    def test_parse_book_extracts_current_page_markup(self):
        html = """
        <html>
          <head><title>家庭收纳1000例 (豆瓣)</title></head>
          <body>
            <span property="v:itemreviewed">家庭收纳1000例</span>
            <div id="mainpic">
              <img src="https://img.example/book.jpg">
            </div>
            <div id="info">
              <span class="pl">作者</span>:
              <a href="/author/1">作者甲</a> /
              <a href="/author/2">作者乙</a><br>
              <span class="pl">出版社:</span>
              <a href="/press/1">出版社甲</a><br>
              <span class="pl">出版时间:</span> 2006-5<br>
              <span class="pl">ISBN:</span> 9787538432855<br>
              <span class="pl">原作名:</span> Original Title<br>
            </div>
            <div class="intro">这是一本收纳书。</div>
          </body>
        </html>
        """

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(html),
        ) as request:
            book = douban.parse_book(
                "https://book.douban.com/subject/1799984/"
            )

        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["timeout"], 30)
        self.assertEqual(book["书籍名"], "家庭收纳1000例")
        self.assertEqual(book["海报"], "https://img.example/book.jpg")
        self.assertEqual(book["作者"], ["author:作者甲", "author:作者乙"])
        self.assertEqual(book["出版社"], ["出版社甲"])
        self.assertEqual(book["出版年份"], "2006")
        self.assertEqual(book["ISBN"], "9787538432855")
        self.assertEqual(book["原作名"], "Original Title")
        self.assertEqual(book["简介"], "这是一本收纳书。")

    def test_parse_book_raises_clean_error_for_blocked_page(self):
        blocked_html = """
        <html>
          <head><title>豆瓣读书</title></head>
          <body>请登录后继续访问</body>
        </html>
        """
        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(blocked_html),
        ):
            with self.assertRaises(ValueError):
                douban.parse_book(
                    "https://book.douban.com/subject/1799984/"
                )

        forbidden = requests.HTTPError(
            "403 Client Error",
            response=FakeResponse("", status_code=403),
        )
        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse("", status_error=forbidden),
        ):
            with self.assertRaises(requests.HTTPError):
                douban.parse_book(
                    "https://book.douban.com/subject/1799984/"
                )

    def test_parse_book_frodo_api_maps_payload_and_skips_unused_authors(self):
        payload = {
            "title": "人类简史",
            "book_subtitle": "从动物到上帝",
            "author": ["尤瓦尔·赫拉利"],
            "press": ["中信出版社"],
            "pubdate": ["2014-11"],
            "pic": {
                "large": "https://img.example/human-history.jpg"
            },
            "intro": "十万年前，地球上至少有六种不同的人。",
        }

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(json_data=payload),
        ) as request:
            book = douban.parse_book_frodo_api(
                "25985021", resolve_author=False
            )

        self.assertEqual(
            request.call_args.args[0],
            f"https://{douban.DOUBAN_API_HOST}/api/v2/book/25985021",
        )
        self.assertIn("apiKey", request.call_args.kwargs["params"])
        self.assertEqual(request.call_args.kwargs["timeout"], 30)
        self.assertEqual(book["书籍名"], "人类简史")
        self.assertEqual(book["副标题"], "从动物到上帝")
        self.assertEqual(book["出版年份"], "2014")
        self.assertEqual(book["出版社"], ["中信出版社"])
        self.assertEqual(
            book["海报"], "https://img.example/human-history.jpg"
        )
        self.assertNotIn("作者", book)

        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(json_data=payload),
        ):
            book = douban.parse_book_frodo_api("25985021")
        self.assertEqual(
            book["作者"], ["author:尤瓦尔·赫拉利"]
        )

    def test_parse_book_api_maps_mobile_payload(self):
        payload = {
            "title": "小家越住越懒",
            "author": ["逯薇"],
            "press": ["中信"],
            "pubdate": ["2026-11"],
            "cover_url": "https://img.example/small-home.jpg",
        }
        with patch.object(
            douban.requests,
            "get",
            return_value=FakeResponse(json_data=payload),
        ) as request:
            book = douban.parse_book_api("39069689")

        self.assertEqual(
            request.call_args.args[0],
            "https://m.douban.com/rexxar/api/v2/book/39069689",
        )
        self.assertEqual(
            request.call_args.kwargs["headers"]["Referer"],
            "https://m.douban.com/book/subject/39069689/",
        )
        self.assertEqual(book["书籍名"], "小家越住越懒")
        self.assertEqual(book["作者"], ["author:逯薇"])
        self.assertEqual(book["出版社"], ["中信"])
        self.assertEqual(book["出版年份"], "2026")
        self.assertEqual(book["海报"], "https://img.example/small-home.jpg")

    def test_insert_book_skips_page_fetch_for_unchanged_existing_book(self):
        link = "https://book.douban.com/subject/1799984/"

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [make_existing_book_page(link)]

            def update_page(self, page_id, properties):
                raise AssertionError("unchanged book should not be updated")

        douban.notion_helper = BatchNotionHelper()
        subjects = {
            "mark": [
                {
                    "subject": {
                        "title": "家庭收纳1000例",
                        "url": link,
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "mark",
                }
            ],
            "doing": [],
            "done": [],
        }
        output = StringIO()
        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ), patch.object(
            douban,
            "parse_book_frodo_api",
            side_effect=AssertionError("unchanged book should not fetch API"),
        ), patch.object(
            douban,
            "parse_book_api",
            side_effect=AssertionError("unchanged book should not fetch API"),
        ), patch.object(
            douban,
            "parse_book",
            side_effect=AssertionError("unchanged book should not fetch page"),
        ), redirect_stdout(output):
            douban.insert_book()

        self.assertIn("无变化 1 条", output.getvalue())

    def test_insert_book_updates_existing_basic_fields_without_page_fetch(self):
        link = "https://book.douban.com/subject/1799984/"
        updated = []
        date_relations = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [make_existing_book_page(link)]

            def get_date_relation(self, properties, date):
                date_relations.append(properties)

            def update_page(self, page_id, properties):
                updated.append((page_id, properties))

        douban.notion_helper = BatchNotionHelper()
        subjects = {
            "mark": [],
            "doing": [],
            "done": [
                {
                    "subject": {
                        "title": "家庭收纳1000例",
                        "url": link,
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "done",
                    "rating": {"value": 5},
                    "comment": "很好",
                }
            ],
        }
        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ), patch.object(
            douban,
            "parse_book_frodo_api",
            side_effect=AssertionError("existing book should not fetch API"),
        ), patch.object(
            douban,
            "parse_book_api",
            side_effect=AssertionError("existing book should not fetch API"),
        ), patch.object(
            douban,
            "parse_book",
            side_effect=AssertionError("existing book should not fetch page"),
        ):
            douban.insert_book()

        self.assertEqual(len(updated), 1)
        page_id, properties = updated[0]
        self.assertEqual(page_id, "page-book")
        self.assertEqual(properties["状态"], {"status": {"name": "读过"}})
        self.assertEqual(
            properties["评分"], {"select": {"name": douban.rating[5]}}
        )
        self.assertEqual(
            properties["短评"]["rich_text"][0]["text"]["content"], "很好"
        )
        self.assertNotIn("出版年份", properties)
        self.assertEqual(len(date_relations), 1)

    def test_insert_book_backfills_existing_metadata_via_api_only(self):
        link = "https://book.douban.com/subject/1799984/"
        updated = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [make_existing_book_page(link, year=None)]

            def get_date_relation(self, properties, date):
                raise AssertionError(
                    "metadata-only backfill should preserve date relations"
                )

            def update_page(self, page_id, properties):
                updated.append((page_id, properties))

        douban.notion_helper = BatchNotionHelper()
        subjects = {
            "mark": [
                {
                    "subject": {
                        "title": "家庭收纳1000例",
                        "url": link,
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "mark",
                    "tags": ["收纳", "生活"],
                }
            ],
            "doing": [],
            "done": [],
        }
        api_book = {
            "书籍名": "家庭收纳1000例",
            "副标题": "从动物到上帝",
            "出版年份": "2006",
            "作者": ["author:新作者"],
            "出版社": ["新出版社"],
            "海报": "https://img.example/new-cover.jpg",
            "简介": "新简介",
        }

        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ), patch.object(
            douban,
            "parse_book_frodo_api",
            return_value=api_book,
        ) as parse_api, patch.object(
            douban,
            "parse_book",
            side_effect=AssertionError("backfill should not fetch HTML page"),
        ):
            douban.insert_book()

        parse_api.assert_called_once()
        self.assertFalse(parse_api.call_args.kwargs["resolve_author"])
        self.assertEqual(len(updated), 1)
        page_id, properties = updated[0]
        self.assertEqual(page_id, "page-book")
        self.assertEqual(
            properties["出版年份"], {"select": {"name": "2006"}}
        )
        self.assertEqual(
            properties["副标题"]["rich_text"][0]["text"]["content"],
            "从动物到上帝",
        )
        self.assertEqual(
            properties["简介"]["rich_text"][0]["text"]["content"], "新简介"
        )
        self.assertEqual(
            properties["分类"]["relation"],
            [
                {"id": "category:收纳"},
                {"id": "category:生活"},
            ],
        )
        for key in ("作者", "出版社", "海报", "ISBN", "状态", "日期"):
            self.assertNotIn(key, properties)

    def test_insert_book_backfills_notion_only_history_via_api(self):
        link = "https://book.douban.com/subject/1799984/"
        updated = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return [make_existing_book_page(link, year=None)]

            def update_page(self, page_id, properties):
                updated.append((page_id, properties))

        douban.notion_helper = BatchNotionHelper()
        api_book = {
            "书籍名": "家庭收纳1000例",
            "出版年份": "2006",
            "简介": "历史补全简介",
        }
        output = StringIO()
        with patch.object(douban, "fetch_subjects", return_value=[]), patch.object(
            douban,
            "parse_book_frodo_api",
            return_value=api_book,
        ), patch.object(
            douban,
            "parse_book",
            side_effect=AssertionError("history backfill should not fetch HTML"),
        ), redirect_stdout(output):
            douban.insert_book()

        self.assertEqual(len(updated), 1)
        page_id, properties = updated[0]
        self.assertEqual(page_id, "page-book")
        self.assertEqual(
            properties["出版年份"], {"select": {"name": "2006"}}
        )
        self.assertEqual(
            properties["简介"]["rich_text"][0]["text"]["content"],
            "历史补全简介",
        )
        self.assertNotIn("作者", properties)
        self.assertIn("其中历史补全 1 条", output.getvalue())

    def test_insert_book_uses_api_and_supplements_new_book_from_page(self):
        link = "https://book.douban.com/subject/25985021/"
        created = []
        date_relations = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return []

            def get_date_relation(self, properties, date):
                date_relations.append(properties)

            def create_page(self, parent, properties, icon):
                created.append((parent, properties, icon))

        douban.notion_helper = BatchNotionHelper()
        subjects = {
            "mark": [],
            "doing": [],
            "done": [
                {
                    "subject": {
                        "title": "人类简史",
                        "url": link,
                        "type": "book",
                        "pic": {"large": "https://img.example/subject.jpg"},
                        "author": ["尤瓦尔·赫拉利"],
                        "press": ["中信"],
                        "intro": "主题简介",
                        "year": "2014",
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "done",
                    "rating": {"value": 5},
                    "comment": "好书",
                    "tags": ["历史"],
                }
            ],
        }
        api_book = {
            "书籍名": "人类简史",
            "副标题": "从动物到上帝",
            "出版年份": "2014",
            "作者": ["author:尤瓦尔·赫拉利"],
            "出版社": ["中信出版社"],
            "海报": "https://img.example/api-cover.jpg",
            "简介": "API 简介",
        }
        page_book = {
            "书籍名": "人类简史",
            "ISBN": "9787508647357",
            "原作名": "Sapiens",
            "出版社": ["HTML 出版社"],
            "海报": "https://img.example/html-cover.jpg",
        }

        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ), patch.object(
            douban,
            "parse_book_frodo_api",
            return_value=api_book,
        ) as parse_api, patch.object(
            douban,
            "parse_book_api",
            side_effect=AssertionError("frodo API should be used first"),
        ), patch.object(
            douban,
            "parse_book",
            return_value=page_book,
        ) as parse_page:
            douban.insert_book()

        parse_api.assert_called_once()
        parse_page.assert_called_once()
        self.assertFalse(parse_page.call_args.kwargs["resolve_author"])
        self.assertEqual(len(created), 1)
        parent, properties, icon = created[0]
        self.assertEqual(parent["database_id"], "book")
        self.assertEqual(
            properties["书籍名"]["title"][0]["text"]["content"], "人类简史"
        )
        self.assertEqual(
            properties["副标题"]["rich_text"][0]["text"]["content"],
            "从动物到上帝",
        )
        self.assertEqual(
            properties["ISBN"]["rich_text"][0]["text"]["content"],
            "9787508647357",
        )
        self.assertEqual(
            properties["原作名"]["rich_text"][0]["text"]["content"],
            "Sapiens",
        )
        self.assertEqual(
            properties["出版年份"], {"select": {"name": "2014"}}
        )
        self.assertEqual(
            properties["作者"]["relation"],
            [{"id": "author:尤瓦尔·赫拉利"}],
        )
        self.assertEqual(
            properties["出版社"]["multi_select"],
            [{"name": "中信出版社"}],
        )
        self.assertEqual(
            properties["海报"]["files"][0]["external"]["url"],
            "https://img.example/api-cover.jpg",
        )
        self.assertEqual(
            properties["简介"]["rich_text"][0]["text"]["content"],
            "API 简介",
        )
        self.assertEqual(
            properties["分类"]["relation"], [{"id": "category:历史"}]
        )
        self.assertEqual(properties["状态"], {"status": {"name": "读过"}})
        self.assertEqual(
            properties["评分"], {"select": {"name": douban.rating[5]}}
        )
        self.assertEqual(
            properties["短评"]["rich_text"][0]["text"]["content"], "好书"
        )
        self.assertEqual(
            icon,
            {
                "type": "external",
                "external": {"url": "https://img.example/api-cover.jpg"},
            },
        )
        self.assertEqual(len(date_relations), 1)

    def test_insert_book_creates_new_book_when_page_is_blocked(self):
        link = "https://book.douban.com/subject/1799984/"
        created = []

        class BatchNotionHelper(FakeNotionHelper):
            def query_all(self, database_id):
                return []

            def get_date_relation(self, properties, date):
                return None

            def create_page(self, parent, properties, icon):
                created.append((parent, properties, icon))

        douban.notion_helper = BatchNotionHelper()
        subjects = {
            "mark": [
                {
                    "subject": {
                        "title": "家庭收纳1000例",
                        "url": link,
                        "pic": {"large": "https://img.example/cover.jpg"},
                    },
                    "create_time": "2026-01-01T12:00:00Z",
                    "status": "mark",
                }
            ],
            "doing": [],
            "done": [],
        }
        api_book = {
            "书籍名": "家庭收纳1000例",
            "出版年份": "2006",
            "作者": ["author:作者甲"],
            "出版社": ["出版社甲"],
            "海报": "https://img.example/cover.jpg",
        }
        with patch.object(
            douban,
            "fetch_subjects",
            side_effect=lambda user, type_, status: subjects[status],
        ), patch.object(
            douban,
            "parse_book_frodo_api",
            return_value=api_book,
        ), patch.object(
            douban,
            "parse_book",
            side_effect=ValueError("豆瓣读书页面缺少书名"),
        ):
            douban.insert_book()

        self.assertEqual(len(created), 1)
        _, properties, _ = created[0]
        self.assertEqual(
            properties["书籍名"]["title"][0]["text"]["content"],
            "家庭收纳1000例",
        )
        self.assertEqual(
            properties["出版年份"], {"select": {"name": "2006"}}
        )
        self.assertNotIn("ISBN", properties)


if __name__ == "__main__":
    unittest.main()
