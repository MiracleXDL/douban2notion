import argparse
import json
import os
import re
from bs4 import BeautifulSoup
import pendulum
from retrying import retry
import requests
from notion_helper import NotionHelper
import utils
import feedparser
import re
from datetime import datetime
DOUBAN_API_HOST = os.getenv("DOUBAN_API_HOST", "frodo.douban.com")
DOUBAN_API_KEY = os.getenv("DOUBAN_API_KEY", "0ac44ae016490db2204ce0a042db2916")
DOUBAN_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)
ENDPOINT_FAILURE_THRESHOLD = 5
CORE_METADATA_FIELDS = ("又名", "上映年份", "分类", "制片地区", "语言")
MOVIE_METADATA_FIELDS = (
    "上映年份",
    "制片地区",
    "分类",
    "语言",
    "又名",
    "上映日期",
    "片长时间",
    "集数",
    "演员",
    "导演",
    "海报",
)
BOOK_CORE_METADATA_FIELDS = ("书籍名", "出版年份", "作者", "出版社", "海报")
BOOK_METADATA_FIELDS = (
    "书籍名",
    "副标题",
    "原作名",
    "出版年份",
    "ISBN",
    "作者",
    "海报",
    "分类",
    "简介",
    "出版社",
)

from config import (
    movie_properties_type_dict,
    book_properties_type_dict,
    BOOK_ICON_URL,
    TAG_ICON_URL,
    USER_ICON_URL,
)
from utils import get_icon
from dotenv import load_dotenv

load_dotenv()
rating = {
    1: "⭐️",
    2: "⭐️⭐️",
    3: "⭐️⭐️⭐️",
    4: "⭐️⭐️⭐️⭐️",
    5: "⭐️⭐️⭐️⭐️⭐️",
}
movie_status = {
    "mark": "想看",
    "doing": "在看",
    "done": "看过",
}
book_status = {
    "mark": "想读",
    "doing": "在读",
    "done": "读过",
}
AUTH_TOKEN = os.getenv("AUTH_TOKEN")

headers = {
    "host": DOUBAN_API_HOST,
    "authorization": f"Bearer {AUTH_TOKEN}" if AUTH_TOKEN else "",
    "user-agent": "User-Agent: Mozilla/5.0 (iPhone; CPU iPhone OS 15_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.16(0x18001023) NetType/WIFI Language/zh_CN",
    "referer": "https://servicewechat.com/wx2f9b06c1de1ccfca/84/page-frame.html",
    "Cookie":os.getenv("COOKIE")
}

parse_headers = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36",
    "Cookie": os.getenv("COOKIE")
}


@retry(stop_max_attempt_number=3, wait_fixed=5000)
def fetch_subjects(user, type_, status):
    offset = 0
    page = 0
    url = f"https://{DOUBAN_API_HOST}/api/v2/user/{user}/interests"
    total = 0
    results = []
    while True:
        params = {
            "type": type_,
            "count": 50,
            "status": status,
            "start": offset,
            "apiKey": DOUBAN_API_KEY,
        }
        response = requests.get(url, headers=headers, params=params, timeout=30)
        response.raise_for_status()
        response_data = response.json()
        interests = response_data.get("interests") or []
        if len(interests) == 0:
            break
        results.extend(interests)
        print(f"total = {total}")
        print(f"size = {len(results)}")
        page += 1
        offset = page * 50
    return results



def insert_movie():
    notion_movies = notion_helper.query_all(database_id=notion_helper.movie_database_id)
    notion_movie_dict = {}
    for i in notion_movies:
        movie = {}
        for key, value in i.get("properties").items():
            movie[key] = utils.get_property_value(value)
        notion_movie_dict[movie.get("豆瓣链接")] = {
            "短评": movie.get("短评"),
            "状态": movie.get("状态"),
            "观影日期": movie.get("观影日期"),
            "评分": movie.get("评分"),
            **{key: movie.get(key) for key in MOVIE_METADATA_FIELDS},
            "page_id": i.get("id"),
        }
    results = []
    for i in movie_status.keys():
        results.extend(fetch_subjects(douban_name, "movie", i))
    summary = {
        "total": len(results),
        "inserted": 0,
        "updated": 0,
        "backfilled": 0,
        "history_backfilled": 0,
        "unchanged": 0,
        "fallback": 0,
        "incomplete": 0,
        "skipped": 0,
    }
    metadata_state = {
        "frodo_failures": 0,
        "frodo_disabled": False,
        "api_failures": 0,
        "api_disabled": False,
        "page_failures": 0,
        "page_disabled": False,
        "abstract_failures": 0,
        "abstract_disabled": False,
    }
    seen_links = set()
    for result in results:
        movie = {}
        subject = result.get("subject") or {}
        if (
            subject.get("title") == "未知电影" or subject.get("title") == "未知电视剧"
        ) and subject.get("url") in unknown_dict:
            unknown = unknown_dict.get(subject.get("url"))
            subject["title"] = unknown.get("title")
            subject.setdefault("pic", {})["large"] = unknown.get("img")
        link = subject.get("url")
        if not link:
            print("跳过一条没有豆瓣链接的电影记录")
            summary["skipped"] += 1
            continue
        seen_links.add(link)
        create_time = result.get("create_time")
        create_time = pendulum.parse(create_time, tz=utils.tz)
        # 时间上传到Notion会丢掉秒的信息，这里直接将秒设置为0
        create_time = create_time.replace(second=0)
        movie["电影名"] = subject.get("title")
        movie["观影日期"] = create_time.int_timestamp
        movie["豆瓣链接"] = link
        movie["状态"] = movie_status.get(result.get("status"))
        if result.get("rating"):
            movie["评分"] = rating.get(result.get("rating").get("value"))
        if result.get("comment"):
            movie["短评"] = result.get("comment")
        existing_movie = notion_movie_dict.get(movie.get("豆瓣链接"))
        if existing_movie:
            basic_changed = (
                existing_movie.get("观影日期") != movie.get("观影日期")
                or existing_movie.get("短评") != movie.get("短评")
                or existing_movie.get("状态") != movie.get("状态")
                or existing_movie.get("评分") != movie.get("评分")
            )
            missing_metadata = _metadata_is_incomplete(existing_movie)
            backfill_updates = {}
            if missing_metadata:
                metadata, source = _fetch_movie_metadata(link, subject, metadata_state)
                if source not in ("frodo_api", "api"):
                    summary["fallback"] += 1
                backfill_updates = _metadata_backfill_updates(
                    existing_movie, metadata
                )
                if backfill_updates:
                    movie.update(backfill_updates)
                    summary["backfilled"] += 1
                if _metadata_is_incomplete({**existing_movie, **backfill_updates}):
                    summary["incomplete"] += 1
            if basic_changed or backfill_updates:
                properties = utils.get_properties(movie, movie_properties_type_dict)
                notion_helper.get_date_relation(properties, create_time)
                notion_helper.update_page(
                    page_id=existing_movie.get("page_id"), properties=properties
                )
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
            continue

        metadata, source = _fetch_movie_metadata(link, subject, metadata_state)
        if source not in ("frodo_api", "api"):
            summary["fallback"] += 1
        movie.update(metadata)
        if _metadata_is_incomplete(movie):
            summary["incomplete"] += 1

        if not movie.get("电影名"):
            print("跳过一条没有电影名的记录")
            summary["skipped"] += 1
            continue

        print(f"插入{movie.get('电影名')}")
        movie["类型"] = subject.get("type")
        properties = utils.get_properties(movie, movie_properties_type_dict)
        notion_helper.get_date_relation(properties, create_time)
        parent = {
            "database_id": notion_helper.movie_database_id,
            "type": "database_id",
        }
        notion_helper.create_page(
            parent=parent,
            properties=properties,
            icon=get_icon(movie.get("海报") or TAG_ICON_URL),
        )
        summary["inserted"] += 1

    for link, existing_movie in notion_movie_dict.items():
        if not link or link in seen_links:
            continue
        if not _metadata_is_incomplete(existing_movie):
            continue
        metadata, source = _fetch_movie_metadata(link, {}, metadata_state)
        if source not in ("frodo_api", "api"):
            summary["fallback"] += 1
        backfill_updates = _metadata_backfill_updates(existing_movie, metadata)
        if not backfill_updates:
            continue
        properties = utils.get_properties(
            backfill_updates, movie_properties_type_dict
        )
        notion_helper.update_page(
            page_id=existing_movie.get("page_id"), properties=properties
        )
        summary["backfilled"] += 1
        summary["history_backfilled"] += 1
        summary["updated"] += 1

    print(
        "同步汇总："
        f"共 {summary['total']} 条，"
        f"新增 {summary['inserted']} 条，"
        f"更新 {summary['updated']} 条，"
        f"补全 {summary['backfilled']} 条，"
        f"其中历史补全 {summary['history_backfilled']} 条，"
        f"无变化 {summary['unchanged']} 条，"
        f"备用来源 {summary['fallback']} 条，"
        f"资料仍不完整 {summary['incomplete']} 条，"
        f"跳过 {summary['skipped']} 条"
    )


def insert_book():
    notion_books = notion_helper.query_all(database_id=notion_helper.book_database_id)
    notion_book_dict = {}
    for i in notion_books:
        book = {}
        for key, value in i.get("properties").items():
            book[key] = utils.get_property_value(value)
        notion_book_dict[book.get("豆瓣链接")] = {
            "短评": book.get("短评"),
            "状态": book.get("状态"),
            "日期": book.get("日期"),
            "评分": book.get("评分"),
            **{key: book.get(key) for key in BOOK_METADATA_FIELDS},
            "page_id": i.get("id"),
        }
    results = []
    for i in book_status.keys():
        results.extend(fetch_subjects(douban_name, "book", i))
    summary = {
        "total": len(results),
        "inserted": 0,
        "updated": 0,
        "backfilled": 0,
        "history_backfilled": 0,
        "unchanged": 0,
        "fallback": 0,
        "incomplete": 0,
        "skipped": 0,
    }
    metadata_state = {
        "frodo_failures": 0,
        "frodo_disabled": False,
        "api_failures": 0,
        "api_disabled": False,
        "page_failures": 0,
        "page_disabled": False,
    }
    seen_links = set()
    for result in results:
        subject = result.get("subject") or {}
        link = subject.get("url")
        if not link:
            print("跳过一条没有豆瓣链接的图书记录")
            summary["skipped"] += 1
            continue
        seen_links.add(link)
        create_time = result.get("create_time")
        create_time = pendulum.parse(create_time, tz=utils.tz)
        # 时间上传到Notion会丢掉秒的信息，这里直接将秒设置为0
        create_time = create_time.replace(second=0)
        basic_book = {
            "日期": create_time.int_timestamp,
            "豆瓣链接": link,
            "状态": book_status.get(result.get("status")),
        }
        if result.get("rating"):
            basic_book["评分"] = rating.get(result.get("rating").get("value"))
        if result.get("comment"):
            basic_book["短评"] = result.get("comment")

        existing_book = notion_book_dict.get(link)
        if existing_book:
            basic_changed = (
                existing_book.get("日期") != basic_book.get("日期")
                or existing_book.get("短评") != basic_book.get("短评")
                or existing_book.get("状态") != basic_book.get("状态")
                or existing_book.get("评分") != basic_book.get("评分")
            )
            backfill_updates = {}
            if _book_metadata_is_incomplete(existing_book):
                metadata, source = _fetch_book_metadata(
                    link,
                    subject,
                    metadata_state,
                    include_page=False,
                    resolve_author=not _has_value(existing_book.get("作者")),
                )
                if source not in ("frodo_api", "api"):
                    summary["fallback"] += 1
                backfill_updates = _book_metadata_backfill_updates(
                    existing_book, metadata
                )
                if not _has_value(existing_book.get("分类")):
                    tag_names = _book_tag_names(result.get("tags"))
                    if tag_names:
                        backfill_updates["分类"] = _get_relation_ids(
                            tag_names,
                            notion_helper.category_database_id,
                            TAG_ICON_URL,
                        )
                if backfill_updates:
                    summary["backfilled"] += 1
                if _book_metadata_is_incomplete(
                    {**existing_book, **backfill_updates}
                ):
                    summary["incomplete"] += 1
            if basic_changed or backfill_updates:
                update_data = {}
                if basic_changed:
                    update_data.update(basic_book)
                update_data.update(backfill_updates)
                properties = utils.get_properties(
                    update_data, book_properties_type_dict
                )
                if basic_changed:
                    notion_helper.get_date_relation(properties, create_time)
                notion_helper.update_page(
                    page_id=existing_book.get("page_id"), properties=properties
                )
                summary["updated"] += 1
            else:
                summary["unchanged"] += 1
            continue

        metadata, source = _fetch_book_metadata(
            link,
            subject,
            metadata_state,
            include_page=True,
            resolve_author=True,
        )
        if source not in ("frodo_api", "api"):
            summary["fallback"] += 1
        if source in ("frodo_api", "api") and not metadata_state["page_disabled"]:
            metadata = _supplement_book_from_page(
                link, subject, metadata, metadata_state
            )

        book = dict(basic_book)
        book.update(metadata)
        tag_names = _book_tag_names(result.get("tags"))
        if tag_names:
            book["分类"] = _get_relation_ids(
                tag_names,
                notion_helper.category_database_id,
                TAG_ICON_URL,
            )
        if not _has_value(book.get("出版社")):
            press = _split_book_publishers(subject.get("press"))
            if press:
                book["出版社"] = press
        if not _has_value(book.get("简介")):
            intro = _clean_text(subject.get("intro"))
            if intro:
                book["简介"] = intro
        if _book_metadata_is_incomplete(book):
            summary["incomplete"] += 1
        if not _has_value(book.get("书籍名")):
            print("跳过一条没有书名的记录")
            summary["skipped"] += 1
            continue

        print(f"插入{book.get('书籍名')}")
        properties = utils.get_properties(book, book_properties_type_dict)
        notion_helper.get_date_relation(properties, create_time)
        parent = {
            "database_id": notion_helper.book_database_id,
            "type": "database_id",
        }
        notion_helper.create_page(
            parent=parent,
            properties=properties,
            icon=get_icon(book.get("海报") or BOOK_ICON_URL),
        )
        summary["inserted"] += 1

    for link, existing_book in notion_book_dict.items():
        if not link or link in seen_links:
            continue
        if not _book_metadata_is_incomplete(existing_book):
            continue
        metadata, source = _fetch_book_metadata(
            link,
            {},
            metadata_state,
            include_page=False,
            resolve_author=not _has_value(existing_book.get("作者")),
        )
        if source not in ("frodo_api", "api"):
            summary["fallback"] += 1
        backfill_updates = _book_metadata_backfill_updates(
            existing_book, metadata
        )
        if not backfill_updates:
            continue
        properties = utils.get_properties(
            backfill_updates, book_properties_type_dict
        )
        notion_helper.update_page(
            page_id=existing_book.get("page_id"), properties=properties
        )
        summary["backfilled"] += 1
        summary["history_backfilled"] += 1
        summary["updated"] += 1

    print(
        "图书同步汇总："
        f"共 {summary['total']} 条，"
        f"新增 {summary['inserted']} 条，"
        f"更新 {summary['updated']} 条，"
        f"补全 {summary['backfilled']} 条，"
        f"其中历史补全 {summary['history_backfilled']} 条，"
        f"无变化 {summary['unchanged']} 条，"
        f"备用来源 {summary['fallback']} 条，"
        f"资料仍不完整 {summary['incomplete']} 条，"
        f"跳过 {summary['skipped']} 条"
    )


def parse_interests():
    items = feedparser.parse(
        f"https://www.douban.com/feed/people/{douban_name}/interests"
    )
    pattern = r'<img [^>]*src="([^"]+)"'
    for item in items.get("entries"):
        match = re.search(pattern, item.get("summary"))
        if match:
            img_url = match.group(1)
            unknown_dict[item.get("link").replace("http:", "https:")] = {
                "title": item.get("title")[2:],
                "img": img_url,
            }
        else:
            print("没有找到图片链接")


unknown_dict = {}



def extract_earliest_date(dates):
    # 正则表达式去掉括号内的内容
    cleaned_dates = [
        re.sub(r"\(.*?\)", "", date).strip()
        for date in dates
        if date
    ]
    # 过滤出有效的日期格式
    valid_dates = []
    for date in cleaned_dates:
        match = re.search(r"\d{4}-\d{1,2}-\d{1,2}", date)
        if not match:
            continue
        try:
            valid_dates.append(datetime.strptime(match.group(), "%Y-%m-%d"))
        except ValueError:
            pass
    # 返回最早的日期
    if valid_dates:
        earliest_date = min(valid_dates)
        return earliest_date.strftime("%Y-%m-%d")
    return None


def _clean_text(value):
    if value is None:
        return None
    if hasattr(value, "get_text"):
        value = value.get_text(" ", strip=True)
    else:
        value = str(value)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def _extract_label_value(label):
    values = []
    for sibling in label.next_siblings:
        if getattr(sibling, "name", None) == "br":
            break
        if getattr(sibling, "name", None) == "span" and "pl" in (
            sibling.get("class") or []
        ):
            break
        text = _clean_text(sibling)
        if text:
            values.append(text)
    return " ".join(values).strip() or None


def _extract_year(soup, release_dates):
    year_tag = soup.find("span", {"class": "year"})
    year_text = _clean_text(year_tag)
    if year_text:
        match = re.search(r"\d{4}", year_text)
        if match:
            return match.group()
    for date in release_dates:
        match = re.search(r"\d{4}", date or "")
        if match:
            return match.group()
    return None


def _extract_title(soup, fallback_title=None):
    candidates = [
        _clean_text(soup.find(property="v:itemreviewed")),
        _clean_text(fallback_title),
        _clean_text(soup.find("h1")),
    ]
    generic_titles = {
        "豆瓣电影",
        "豆瓣",
        "未知电影",
        "未知电视剧",
        "页面提示",
        "请求过于频繁",
        "页面不存在",
    }

    def is_usable(candidate):
        if not candidate or candidate in generic_titles:
            return False
        return not any(
            marker in candidate
            for marker in ("需要验证", "请登录", "访问受限", "请求频繁")
        )

    for candidate in candidates:
        if is_usable(candidate):
            return candidate

    for tag in soup.find_all("meta"):
        if tag.get("property") == "og:title" or tag.get("name") == "title":
            candidate = _clean_text(tag.get("content"))
            if candidate:
                candidate = re.sub(r"\s*[-|｜]\s*豆瓣.*$", "", candidate).strip()
                if is_usable(candidate):
                    return candidate

    document_title = _clean_text(soup.find("title"))
    if document_title:
        document_title = re.sub(r"\s*[-|｜]\s*豆瓣.*$", "", document_title).strip()
        if is_usable(document_title):
            return document_title
    return None


def _extract_cover(soup, fallback_cover=None):
    mainpic = soup.find(id="mainpic")
    image = mainpic.find("img") if mainpic else None
    if image:
        for attribute in ("src", "data-src", "data-original"):
            cover = _clean_text(image.get(attribute))
            if cover:
                return cover
    return _clean_text(fallback_cover)


def _split_info_values(value):
    if not value:
        return []
    return [
        item.strip()
        for item in re.split(r"\s*(?:/|／|、|,|，|;|；)\s*", value)
        if item.strip()
    ]


def _extract_count(value):
    value = _clean_text(value)
    if not value:
        return None
    match = re.search(r"\d+", value)
    return int(match.group()) if match else None


def _has_value(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return value != 0


def _clean_list(values):
    if not values:
        return []
    if isinstance(values, str):
        values = [values]
    cleaned = []
    for value in values:
        text = _clean_text(value)
        if text:
            cleaned.append(text)
    return cleaned


def _extract_year_value(value):
    match = re.search(r"\d{4}", _clean_text(value) or "")
    return match.group() if match else None


def _extract_subject_id(link):
    match = re.search(r"/subject/(\d+)", link or "")
    return match.group(1) if match else None


def _is_not_found_error(error):
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None) == 404


def _endpoint_failed(state, prefix, error, label):
    if _is_not_found_error(error):
        state[f"{prefix}_failures"] = 0
        return
    state[f"{prefix}_failures"] += 1
    if (
        state[f"{prefix}_failures"] >= ENDPOINT_FAILURE_THRESHOLD
        and not state[f"{prefix}_disabled"]
    ):
        state[f"{prefix}_disabled"] = True
        print(f"{label}连续失败，本轮后续改用备用来源")


def _metadata_is_incomplete(movie):
    missing = sum(
        not _has_value(movie.get(key)) for key in CORE_METADATA_FIELDS
    )
    return missing >= 2


def _metadata_backfill_updates(existing_movie, metadata):
    updates = {}
    for key in MOVIE_METADATA_FIELDS:
        value = metadata.get(key)
        if not _has_value(existing_movie.get(key)) and _has_value(value):
            updates[key] = value
    return updates


def _book_metadata_is_incomplete(book):
    return any(
        not _has_value(book.get(key)) for key in BOOK_CORE_METADATA_FIELDS
    )


def _book_metadata_backfill_updates(existing_book, metadata):
    updates = {}
    for key in BOOK_METADATA_FIELDS:
        value = metadata.get(key)
        if not _has_value(existing_book.get(key)) and _has_value(value):
            updates[key] = value
    return updates


def _get_relation_ids(names, database_id, icon):
    return [
        notion_helper.get_relation_id(name, database_id, icon)
        for name in names
        if name
    ]


def _subject_names(items):
    if isinstance(items, str):
        items = [items]
    names = []
    for item in items or []:
        if isinstance(item, dict):
            name = _clean_text(item.get("name"))
        else:
            name = _clean_text(item)
        if name:
            names.append(name)
    return names


def _fallback_movie_info(subject):
    subject = subject or {}
    pic = subject.get("pic") or {}
    cover = None
    for key in ("large", "normal", "small"):
        cover = _clean_text(pic.get(key))
        if cover:
            break

    actors = []
    subject_actors = subject.get("actors") or []
    if isinstance(subject_actors, str):
        subject_actors = [subject_actors]
    for item in subject_actors:
        if isinstance(item, dict):
            name = _clean_text(item.get("name"))
        else:
            name = _clean_text(item)
        if name:
            actors.extend(part.strip() for part in name.split("/") if part.strip())

    genres = _subject_names(subject.get("genres"))
    directors = _subject_names(subject.get("directors"))
    return {
        "电影名": _clean_text(subject.get("title")),
        "上映年份": _extract_year_value(subject.get("year")),
        "制片地区": [],
        "分类": _get_relation_ids(
            genres, notion_helper.category_database_id, TAG_ICON_URL
        ),
        "语言": [],
        "又名": "",
        "上映日期": None,
        "片长时间": None,
        "集数": None,
        "演员": _get_relation_ids(
            actors[:5], notion_helper.actor_database_id, USER_ICON_URL
        ),
        "导演": _get_relation_ids(
            directors[:5], notion_helper.director_database_id, USER_ICON_URL
        ),
        "海报": cover,
    }


def _fill_missing_movie_info(info, subject):
    if all(_has_value(info.get(key)) for key in CORE_METADATA_FIELDS):
        return info
    fallback = _fallback_movie_info(subject)
    for key, value in fallback.items():
        if not _has_value(info.get(key)) and _has_value(value):
            info[key] = value
    return info


def _movie_info_from_api_payload(data, fallback_subject=None):
    if not isinstance(data, dict) or not _clean_text(data.get("title")):
        raise ValueError("豆瓣详情接口返回格式异常")

    fallback_subject = fallback_subject or {}
    genres = _clean_list(data.get("genres"))
    countries = _clean_list(data.get("countries"))
    languages = _clean_list(data.get("languages"))
    aka = _clean_list(data.get("aka"))
    pubdates = _clean_list(data.get("pubdate"))
    release_date_value = _clean_text(data.get("release_date"))
    if release_date_value:
        pubdates.append(release_date_value)
    durations = _clean_list(data.get("durations"))
    actors = _subject_names(data.get("actors"))
    directors = _subject_names(data.get("directors"))
    pic = data.get("pic") or {}
    fallback_pic = fallback_subject.get("pic") or {}
    cover = (
        _clean_text(pic.get("large"))
        or _clean_text(pic.get("normal"))
        or _clean_text(data.get("cover_url"))
        or _clean_text(fallback_pic.get("large"))
    )
    episodes_count = _extract_count(data.get("episodes_count"))
    return {
        "电影名": _clean_text(data.get("title")),
        "上映年份": _extract_year_value(data.get("year")),
        "制片地区": countries,
        "分类": _get_relation_ids(
            genres, notion_helper.category_database_id, TAG_ICON_URL
        ),
        "语言": languages,
        "又名": " / ".join(aka),
        "上映日期": extract_earliest_date(pubdates),
        "片长时间": " / ".join(durations) or None,
        "集数": episodes_count or None,
        "演员": _get_relation_ids(
            actors[:5], notion_helper.actor_database_id, USER_ICON_URL
        ),
        "导演": _get_relation_ids(
            directors[:5], notion_helper.director_database_id, USER_ICON_URL
        ),
        "海报": cover,
    }


def parse_movie_frodo_api(subject_id, fallback_subject=None):
    url = f"https://{DOUBAN_API_HOST}/api/v2/movie/{subject_id}"
    response = requests.get(
        url,
        params={"apiKey": DOUBAN_API_KEY},
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()
    return _movie_info_from_api_payload(
        response.json(), fallback_subject=fallback_subject
    )


def parse_movie_api(subject_id, fallback_subject=None):
    url = f"https://m.douban.com/rexxar/api/v2/movie/{subject_id}"
    request_headers = {
        "User-Agent": DOUBAN_MOBILE_USER_AGENT,
        "Referer": f"https://m.douban.com/movie/subject/{subject_id}/",
    }
    response = requests.get(url, headers=request_headers, timeout=30)
    response.raise_for_status()
    return _movie_info_from_api_payload(
        response.json(), fallback_subject=fallback_subject
    )


def parse_movie_abstract(subject_id, fallback_subject=None):
    response = requests.get(
        "https://movie.douban.com/j/subject_abstract",
        params={"subject_id": subject_id},
        headers={
            "User-Agent": DOUBAN_MOBILE_USER_AGENT,
            "Referer": f"https://movie.douban.com/subject/{subject_id}/",
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    subject = payload.get("subject") if isinstance(payload, dict) else None
    if not isinstance(subject, dict) or not subject:
        raise ValueError("豆瓣摘要接口缺少电影资料")

    fallback_subject = fallback_subject or {}
    title = _clean_text(fallback_subject.get("title")) or _clean_text(
        subject.get("title")
    )
    if not title:
        raise ValueError("豆瓣摘要接口缺少电影标题")

    region = subject.get("region")
    if isinstance(region, str):
        countries = _split_info_values(region)
    else:
        countries = _clean_list(region)
    genres = _clean_list(subject.get("types"))
    actors = _clean_list(subject.get("actors"))
    directors = _clean_list(subject.get("directors"))
    durations = _clean_list(subject.get("duration"))
    pic = fallback_subject.get("pic") or {}
    cover = _clean_text(pic.get("large")) or _clean_text(pic.get("normal"))
    episodes_count = _extract_count(subject.get("episodes_count"))
    return {
        "电影名": title,
        "上映年份": _extract_year_value(
            subject.get("release_year") or subject.get("title")
        ),
        "制片地区": countries,
        "分类": _get_relation_ids(
            genres, notion_helper.category_database_id, TAG_ICON_URL
        ),
        "语言": [],
        "又名": "",
        "上映日期": None,
        "片长时间": " / ".join(durations) or None,
        "集数": episodes_count or None,
        "演员": _get_relation_ids(
            actors[:5], notion_helper.actor_database_id, USER_ICON_URL
        ),
        "导演": _get_relation_ids(
            directors[:5], notion_helper.director_database_id, USER_ICON_URL
        ),
        "海报": cover,
    }


def _fetch_movie_metadata(link, subject, state):
    subject_id = _extract_subject_id(link)
    if subject_id and not state["frodo_disabled"]:
        try:
            info = parse_movie_frodo_api(subject_id, fallback_subject=subject)
            state["frodo_failures"] = 0
            return _fill_missing_movie_info(info, subject), "frodo_api"
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "frodo", error, "豆瓣微信详情接口")

    if subject_id and not state["api_disabled"]:
        try:
            info = parse_movie_api(subject_id, fallback_subject=subject)
            state["api_failures"] = 0
            return _fill_missing_movie_info(info, subject), "api"
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "api", error, "豆瓣详情接口")

    if not state["page_disabled"]:
        try:
            info = parse_movie(link, fallback_subject=subject)
            if not any(_has_value(info.get(key)) for key in CORE_METADATA_FIELDS):
                raise ValueError("电影页面缺少详情")
            state["page_failures"] = 0
            return _fill_missing_movie_info(info, subject), "page"
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "page", error, "豆瓣电影页面")

    if subject_id and not state["abstract_disabled"]:
        try:
            info = parse_movie_abstract(subject_id, fallback_subject=subject)
            state["abstract_failures"] = 0
            merged = _fallback_movie_info(subject)
            for key, value in info.items():
                if _has_value(value):
                    merged[key] = value
            return merged, "abstract"
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "abstract", error, "豆瓣摘要接口")

    return _fallback_movie_info(subject), "subject"


def parse_movie(link, fallback_subject=None):
    print(link)
    fallback_subject = fallback_subject or {}
    fallback_pic = fallback_subject.get("pic") or {}
    response = requests.get(link, headers=parse_headers, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    title = _extract_title(soup, fallback_subject.get("title"))
    if not title:
        raise ValueError("页面缺少电影标题")

    info = soup.find(id="info")
    cover = _extract_cover(soup, fallback_pic.get("large"))

    # 类型
    genre_names = [
        text
        for text in (_clean_text(tag) for tag in info.find_all(property="v:genre"))
        if text
    ] if info else []
    genre = _get_relation_ids(
        genre_names, notion_helper.category_database_id, TAG_ICON_URL
    )
    country = []
    language = []
    subtitle = ""
    # 导演
    directors = [
        text
        for text in (
            _clean_text(tag) for tag in info.find_all(rel="v:directedBy")
        )
        if text
    ] if info else []
    # 演员
    actors = [
        text
        for text in (_clean_text(tag) for tag in info.find_all(rel="v:starring"))
        if text
    ] if info else []
    release_dates = [
        text
        for text in (
            _clean_text(tag) for tag in info.find_all(property="v:initialReleaseDate")
        )
        if text
    ] if info else []
    release_date = extract_earliest_date(release_dates)
    year = _extract_year(soup, release_dates)
    duration = info.find(property="v:runtime") if info else None
    count = None
    duration = _clean_text(duration)
    if info:
        for span in info.find_all("span", {"class": "pl"}):
            label = (_clean_text(span) or "").rstrip(":：").strip()
            value = _extract_label_value(span)
            if label == "制片国家/地区":
                country = _split_info_values(value)
            if label == "语言":
                language = _split_info_values(value)
            if label == "又名":
                subtitle = value or ""
            if label == "单集片长":
                duration = value or duration
            if label == "集数":
                count = _extract_count(value)
    movie_info = {
        "电影名": title,
        "上映年份": year,
        "制片地区": country,
        "分类": genre,
        "语言": language,
        "又名": subtitle,
        "上映日期": release_date,
        "片长时间": duration,
        "集数": count,
        "演员": _get_relation_ids(
            actors[0:5], notion_helper.actor_database_id, USER_ICON_URL
        ),
        "导演": _get_relation_ids(
            directors[0:5], notion_helper.director_database_id, USER_ICON_URL
        ),
        "海报": cover,
    }
    return movie_info


def _split_book_publishers(values):
    if isinstance(values, str):
        values = [values]
    publishers = []
    for value in values or []:
        text = _clean_text(value)
        if text:
            publishers.extend(_split_info_values(text))
    return publishers


def _book_tag_names(items):
    if isinstance(items, str):
        items = [items]
    names = []
    for item in items or []:
        if isinstance(item, dict):
            item = item.get("name") or item.get("title")
        text = _clean_text(item)
        if text:
            names.append(text)
    return names


def _extract_book_title(soup, fallback_title=None):
    title = _extract_title(soup, fallback_title)
    if not title:
        return None
    title = re.sub(r"\s*[（(]豆瓣[）)]\s*$", "", title).strip()
    generic_titles = {
        "豆瓣读书",
        "豆瓣图书",
        "豆瓣",
        "图书",
        "登录豆瓣",
        "验证码中间页",
        "页面提示",
    }
    if title in generic_titles or any(
        marker in title
        for marker in ("需要验证", "请登录", "访问受限", "请求频繁", "异常请求")
    ):
        return _clean_text(fallback_title)
    return title


def _extract_book_cover(soup, fallback_subject=None):
    fallback_pic = (fallback_subject or {}).get("pic") or {}
    fallback_cover = (
        _clean_text(fallback_pic.get("large"))
        or _clean_text(fallback_pic.get("normal"))
        or _clean_text(fallback_pic.get("small"))
    )
    cover = _extract_cover(soup)
    if cover:
        return cover
    for tag in soup.find_all("meta"):
        if (
            tag.get("property") == "og:image"
            or tag.get("name") == "twitter:image"
        ):
            cover = _clean_text(tag.get("content"))
            if cover:
                return cover
    return fallback_cover


def _fallback_book_info(subject, resolve_author=True):
    subject = subject or {}
    info = {}
    title = _clean_text(subject.get("title"))
    if title:
        info["书籍名"] = title
    pic = subject.get("pic") or {}
    cover = None
    for key in ("large", "normal", "small"):
        cover = _clean_text(pic.get(key))
        if cover:
            break
    if cover:
        info["海报"] = cover
    publishers = _split_book_publishers(subject.get("press"))
    if publishers:
        info["出版社"] = publishers
    authors = _subject_names(subject.get("author"))
    if resolve_author and authors:
        info["作者"] = _get_relation_ids(
            authors[:100],
            notion_helper.author_database_id,
            USER_ICON_URL,
        )
    intro = _clean_text(subject.get("intro"))
    if intro:
        info["简介"] = intro
    year = _extract_year_value(subject.get("pubdate") or subject.get("year"))
    if year:
        info["出版年份"] = year
    subtitle_values = _clean_list(subject.get("subtitle"))
    if subtitle_values:
        info["副标题"] = " / ".join(subtitle_values)
    return info


def _book_info_from_api_payload(
    data, fallback_subject=None, resolve_author=True
):
    if not isinstance(data, dict):
        raise ValueError("豆瓣图书详情接口返回格式异常")
    fallback_subject = fallback_subject or {}
    title = _clean_text(data.get("title"))
    if not title:
        raise ValueError("豆瓣图书详情接口缺少书名")

    info = {"书籍名": title}
    raw_subtitle = data.get("book_subtitle")
    if isinstance(raw_subtitle, list):
        subtitle = " / ".join(_clean_list(raw_subtitle))
    else:
        subtitle = _clean_text(raw_subtitle)
    if not subtitle:
        subtitle = " / ".join(_clean_list(data.get("subtitle")))
    if subtitle:
        info["副标题"] = subtitle

    original_title = _clean_text(
        data.get("original_title") or data.get("original_name")
    )
    if original_title:
        info["原作名"] = original_title
    isbn = _clean_text(data.get("isbn"))
    if isbn:
        info["ISBN"] = isbn

    publishers = _split_book_publishers(data.get("press"))
    if not publishers:
        publishers = _split_book_publishers(fallback_subject.get("press"))
    if publishers:
        info["出版社"] = publishers

    authors = _subject_names(data.get("author")) or _subject_names(
        fallback_subject.get("author")
    )
    if resolve_author and authors:
        info["作者"] = _get_relation_ids(
            authors[:100],
            notion_helper.author_database_id,
            USER_ICON_URL,
        )

    pubdates = _clean_list(data.get("pubdate"))
    pubdate = pubdates[0] if pubdates else None
    year = _extract_year_value(pubdate) or _extract_year_value(
        fallback_subject.get("pubdate") or fallback_subject.get("year")
    )
    if year:
        info["出版年份"] = year

    pic = data.get("pic") or {}
    fallback_pic = fallback_subject.get("pic") or {}
    cover = (
        _clean_text(pic.get("large"))
        or _clean_text(pic.get("normal"))
        or _clean_text(data.get("cover_url"))
        or _clean_text(fallback_pic.get("large"))
        or _clean_text(fallback_pic.get("normal"))
    )
    if cover:
        info["海报"] = cover

    intro = _clean_text(data.get("intro")) or _clean_text(
        fallback_subject.get("intro")
    )
    if intro:
        info["简介"] = intro
    return info


def _fill_missing_book_info(info, subject, resolve_author=True):
    fallback = _fallback_book_info(subject, resolve_author=resolve_author)
    for key, value in fallback.items():
        if not _has_value(info.get(key)) and _has_value(value):
            info[key] = value
    return info


def parse_book_frodo_api(
    subject_id, fallback_subject=None, resolve_author=True
):
    url = f"https://{DOUBAN_API_HOST}/api/v2/book/{subject_id}"
    response = requests.get(
        url,
        params={"apiKey": DOUBAN_API_KEY},
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()
    return _book_info_from_api_payload(
        response.json(),
        fallback_subject=fallback_subject,
        resolve_author=resolve_author,
    )


def parse_book_api(subject_id, fallback_subject=None, resolve_author=True):
    url = f"https://m.douban.com/rexxar/api/v2/book/{subject_id}"
    request_headers = {
        "User-Agent": DOUBAN_MOBILE_USER_AGENT,
        "Referer": f"https://m.douban.com/book/subject/{subject_id}/",
    }
    response = requests.get(url, headers=request_headers, timeout=30)
    response.raise_for_status()
    return _book_info_from_api_payload(
        response.json(),
        fallback_subject=fallback_subject,
        resolve_author=resolve_author,
    )


def _fetch_book_metadata(
    link,
    subject,
    state,
    include_page=True,
    resolve_author=True,
):
    subject_id = _extract_subject_id(link)
    if subject_id and not state["frodo_disabled"]:
        try:
            info = parse_book_frodo_api(
                subject_id,
                fallback_subject=subject,
                resolve_author=resolve_author,
            )
            state["frodo_failures"] = 0
            return (
                _fill_missing_book_info(info, subject, resolve_author),
                "frodo_api",
            )
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "frodo", error, "豆瓣微信图书接口")

    if subject_id and not state["api_disabled"]:
        try:
            info = parse_book_api(
                subject_id,
                fallback_subject=subject,
                resolve_author=resolve_author,
            )
            state["api_failures"] = 0
            return (
                _fill_missing_book_info(info, subject, resolve_author),
                "api",
            )
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "api", error, "豆瓣图书详情接口")

    if include_page and not state["page_disabled"]:
        try:
            info = parse_book(
                link,
                fallback_subject=subject,
                resolve_author=resolve_author,
            )
            if not _has_value(info.get("书籍名")):
                raise ValueError("豆瓣读书页面缺少书名")
            state["page_failures"] = 0
            return (
                _fill_missing_book_info(info, subject, resolve_author),
                "page",
            )
        except (requests.RequestException, ValueError) as error:
            _endpoint_failed(state, "page", error, "豆瓣读书页面")

    return (
        _fallback_book_info(subject, resolve_author=resolve_author),
        "subject",
    )


def _supplement_book_from_page(link, subject, metadata, state):
    if state["page_disabled"]:
        return metadata
    try:
        page_info = parse_book(
            link,
            fallback_subject=subject,
            resolve_author=not _has_value(metadata.get("作者")),
        )
        state["page_failures"] = 0
    except (requests.RequestException, ValueError) as error:
        _endpoint_failed(state, "page", error, "豆瓣读书页面")
        return metadata
    for key in BOOK_METADATA_FIELDS:
        value = page_info.get(key)
        if not _has_value(metadata.get(key)) and _has_value(value):
            metadata[key] = value
    return metadata


def parse_book(link, fallback_subject=None, resolve_author=True):
    print(link)
    fallback_subject = fallback_subject or {}
    response = requests.get(link, headers=parse_headers, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    title = _extract_book_title(soup, fallback_subject.get("title"))
    if not title:
        raise ValueError("豆瓣读书页面缺少书名")
    info = soup.find(id="info")
    if not info:
        raise ValueError("豆瓣读书页面缺少详情")

    fields = {}
    for span in info.find_all("span", {"class": "pl"}):
        label = (_clean_text(span) or "").rstrip(":：").strip()
        if not label:
            continue
        value = _extract_label_value(span)
        if value:
            value = re.sub(r"^[:：]\s*", "", value).strip()
        if value:
            fields[label] = value

    book_info = {"书籍名": title}
    cover = _extract_book_cover(soup, fallback_subject)
    if cover:
        book_info["海报"] = cover
    if fields.get("副标题"):
        book_info["副标题"] = fields["副标题"]
    if fields.get("原作名"):
        book_info["原作名"] = fields["原作名"]
    if fields.get("ISBN"):
        book_info["ISBN"] = fields["ISBN"]
    pubdate = (
        fields.get("出版年")
        or fields.get("出版时间")
        or fields.get("出版日期")
    )
    year = _extract_year_value(pubdate)
    if year:
        book_info["出版年份"] = year
    if fields.get("出版社"):
        publishers = _split_book_publishers(fields["出版社"])
        if publishers:
            book_info["出版社"] = publishers
    if fields.get("作者") and resolve_author:
        authors = _split_info_values(fields["作者"])
        if authors:
            book_info["作者"] = _get_relation_ids(
                authors[:100],
                notion_helper.author_database_id,
                USER_ICON_URL,
            )
    intro = soup.find("div", class_="intro")
    intro_text = _clean_text(intro)
    if intro_text:
        book_info["简介"] = intro_text
    return book_info


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("type")
    options = parser.parse_args()
    type = options.type
    is_movie = True if type == "movie" else False
    notion_helper = NotionHelper(type)
    douban_name = os.getenv("DOUBAN_NAME", None)
    parse_interests()
    if is_movie:
        insert_movie()
    else:
        insert_book()
