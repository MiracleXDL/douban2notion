import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import douban


class FakeResponse:
    def __init__(self, content, status_error=None):
        self.content = content.encode("utf-8")
        self.status_error = status_error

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

    def test_insert_movie_skips_one_bad_page_and_continues(self):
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
                side_effect=[ValueError("页面缺少电影标题"), good_movie],
            ):
                douban.insert_movie()

        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["电影名"]["title"][0]["text"]["content"], "Good Movie")


if __name__ == "__main__":
    unittest.main()
