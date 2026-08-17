"""Free-text province → Shopify province code resolver.

Alias table is a fallback for CJK input and common abbreviations; Shopify's
own `provinces[].name` (typically English) is the primary data source.
"""
from __future__ import annotations

# Aliases are keyed by ISO alpha-2 country code. Values map lowercased
# customer input → Shopify province code. Only countries whose Shopify
# province codes deviate from intuitive forms (e.g. JP-13 instead of 13)
# need entries; other countries rely on Shopify's provinces[].name.
PROVINCE_ALIASES: dict[str, dict[str, str]] = {
    # China — 31 provinces/municipalities/autonomous regions in your-shop fixture.
    # Covers Chinese full names + English names + common short form "内蒙" for
    # Inner Mongolia. Single-char Chinese abbreviations (粤/川/京) intentionally
    # omitted — too ambiguous without context (京 could mean Beijing or Nanjing).
    "CN": {
        # 直辖市
        "beijing": "BJ", "北京": "BJ",
        "shanghai": "SH", "上海": "SH",
        "tianjin": "TJ", "天津": "TJ",
        "chongqing": "CQ", "重庆": "CQ",
        # 省
        "anhui": "AH", "安徽": "AH",
        "fujian": "FJ", "福建": "FJ",
        "gansu": "GS", "甘肃": "GS",
        "guangdong": "GD", "广东": "GD",
        "guangxi": "GX", "广西": "GX",
        "guizhou": "GZ", "贵州": "GZ",
        "hainan": "HI", "海南": "HI",
        "hebei": "HE", "河北": "HE",
        "heilongjiang": "HL", "黑龙江": "HL",
        "henan": "HA", "河南": "HA",
        "hubei": "HB", "湖北": "HB",
        "hunan": "HN", "湖南": "HN",
        "jiangsu": "JS", "江苏": "JS",
        "jiangxi": "JX", "江西": "JX",
        "jilin": "JL", "吉林": "JL",
        "liaoning": "LN", "辽宁": "LN",
        "qinghai": "QH", "青海": "QH",
        "shaanxi": "SN", "陕西": "SN",
        "shandong": "SD", "山东": "SD",
        "shanxi": "SX", "山西": "SX",
        "sichuan": "SC", "四川": "SC",
        "yunnan": "YN", "云南": "YN",
        "zhejiang": "ZJ", "浙江": "ZJ",
        # 自治区
        "inner mongolia": "NM", "内蒙": "NM", "内蒙古": "NM",
        "ningxia": "NX", "宁夏": "NX",
        "xinjiang": "XJ", "新疆": "XJ",
        "xizang": "YZ", "tibet": "YZ", "西藏": "YZ",
    },
    # Japan — Shopify uses "JP-13" style codes (not bare "13")
    "JP": {
        "tokyo": "JP-13", "东京": "JP-13", "東京": "JP-13", "東京都": "JP-13",
        "osaka": "JP-27", "大阪": "JP-27", "大阪府": "JP-27",
        "hokkaido": "JP-01", "北海道": "JP-01",
        "aichi": "JP-23", "爱知": "JP-23", "名古屋": "JP-23",
        "kyoto": "JP-26", "京都": "JP-26", "京都府": "JP-26",
        "fukuoka": "JP-40", "福冈": "JP-40", "福岡": "JP-40",
        "hyogo": "JP-28", "兵库": "JP-28", "兵庫": "JP-28", "神户": "JP-28", "神戸": "JP-28",
        "kanagawa": "JP-14", "神奈川": "JP-14", "横滨": "JP-14", "横浜": "JP-14",
        "saitama": "JP-11", "埼玉": "JP-11",
        "chiba": "JP-12", "千叶": "JP-12", "千葉": "JP-12",
        "okinawa": "JP-47", "冲绳": "JP-47", "沖縄": "JP-47",
        "nagano": "JP-20", "长野": "JP-20",
        "niigata": "JP-15", "新泻": "JP-15", "新潟": "JP-15",
        "shizuoka": "JP-22", "静冈": "JP-22", "静岡": "JP-22",
        "ibaraki": "JP-08", "茨城": "JP-08",
        "tochigi": "JP-09", "枥木": "JP-09", "栃木": "JP-09",
        "gunma": "JP-10", "群马": "JP-10", "群馬": "JP-10",
        "yamanashi": "JP-19", "山梨": "JP-19",
        "toyonama": "JP-16", "富山": "JP-16",
        "ishikawa": "JP-17", "石川": "JP-17",
        "fukui": "JP-18", "福井": "JP-18",
        "gifu": "JP-21", "岐阜": "JP-21",
        "mie": "JP-24", "三重": "JP-24",
        "shiga": "JP-25", "滋贺": "JP-25", "滋賀": "JP-25",
        "nara": "JP-29", "奈良": "JP-29",
        "wakayama": "JP-30", "和歌山": "JP-30",
        "tottori": "JP-31", "鸟取": "JP-31", "鳥取": "JP-31",
        "shimane": "JP-32", "岛根": "JP-32", "島根": "JP-32",
        "okayama": "JP-33", "冈山": "JP-33", "岡山": "JP-33",
        "hiroshima": "JP-34", "广岛": "JP-34", "広島": "JP-34",
        "yamaguchi": "JP-35", "山口": "JP-35",
        "tokushima": "JP-36", "德岛": "JP-36", "徳島": "JP-36",
        "kagawa": "JP-37", "香川": "JP-37",
        "ehime": "JP-38", "爱媛": "JP-38", "愛媛": "JP-38",
        "kochi": "JP-39", "高知": "JP-39",
        "saga": "JP-41", "佐贺": "JP-41", "佐賀": "JP-41",
        "nagasaki": "JP-42", "长崎": "JP-42", "長崎": "JP-42",
        "kumamoto": "JP-43", "熊本": "JP-43",
        "oita": "JP-44", "大分": "JP-44",
        "miyazaki": "JP-45", "宫崎": "JP-45", "宮崎": "JP-45",
        "kagoshima": "JP-46", "鹿儿岛": "JP-46", "鹿児島": "JP-46",
        "akita": "JP-05", "秋田": "JP-05",
        "aomori": "JP-02", "青森": "JP-02",
        "iwate": "JP-03", "岩手": "JP-03",
        "miyagi": "JP-04", "宫城": "JP-04", "宮城": "JP-04",
        "yamagata": "JP-06", "山形": "JP-06",
        "fukushima": "JP-07", "福岛": "JP-07", "福島": "JP-07",
    },
    # United States — state abbreviations + common full names
    "US": {
        "ca": "CA", "california": "CA", "cali": "CA",
        "ny": "NY", "new york": "NY",
        "tx": "TX", "texas": "TX",
        "fl": "FL", "florida": "FL",
        "wa": "WA", "washington": "WA",
        "or": "OR", "oregon": "OR",
        "nv": "NV", "nevada": "NV",
        "az": "AZ", "arizona": "AZ",
        "nm": "NM", "new mexico": "NM",
        "co": "CO", "colorado": "CO",
        "ut": "UT", "utah": "UT",
        "id": "ID", "idaho": "ID",
        "mt": "MT", "montana": "MT",
        "wy": "WY", "wyoming": "WY",
        "nd": "ND", "north dakota": "ND",
        "sd": "SD", "south dakota": "SD",
        "ne": "NE", "nebraska": "NE",
        "ks": "KS", "kansas": "KS",
        "ok": "OK", "oklahoma": "OK",
        "mn": "MN", "minnesota": "MN",
        "ia": "IA", "iowa": "IA",
        "mo": "MO", "missouri": "MO",
        "ar": "AR", "arkansas": "AR",
        "la": "LA", "louisiana": "LA",
        "wi": "WI", "wisconsin": "WI",
        "il": "IL", "illinois": "IL",
        "in": "IN", "indiana": "IN",
        "mi": "MI", "michigan": "MI",
        "oh": "OH", "ohio": "OH",
        "ky": "KY", "kentucky": "KY",
        "tn": "TN", "tennessee": "TN",
        "ms": "MS", "mississippi": "MS",
        "al": "AL", "alabama": "AL",
        "ga": "GA", "georgia": "GA",
        "sc": "SC", "south carolina": "SC",
        "nc": "NC", "north carolina": "NC",
        "va": "VA", "virginia": "VA",
        "wv": "WV", "west virginia": "WV",
        "md": "MD", "maryland": "MD",
        "de": "DE", "delaware": "DE",
        "nj": "NJ", "new jersey": "NJ",
        "pa": "PA", "pennsylvania": "PA",
        "ct": "CT", "connecticut": "CT",
        "ri": "RI", "rhode island": "RI",
        "ma": "MA", "massachusetts": "MA",
        "vt": "VT", "vermont": "VT",
        "nh": "NH", "new hampshire": "NH",
        "me": "ME", "maine": "ME",
        "ak": "AK", "alaska": "AK",
        "hi": "HI", "hawaii": "HI",
        "dc": "DC", "district of columbia": "DC",
        "pr": "PR", "puerto rico": "PR",
    },
    # Spain — Shopify uses single-letter codes (M, B, ...)
    "ES": {
        "madrid": "M", "马德里": "M",
        "barcelona": "B", "巴塞罗那": "B",
        "valencia": "V", "巴伦西亚": "V", "瓦伦西亚": "V",
        "sevilla": "SE", "塞维利亚": "SE",
        "zaragoza": "Z", "萨拉戈萨": "Z",
        "malaga": "MA", "马拉加": "MA", "málaga": "MA",
        "murcia": "MU", "穆尔西亚": "MU",
        "bilbao": "BI", "毕尔巴鄂": "BI",
        "asturias": "O", "阿斯图里亚斯": "O",
        "galicia": "C", "加利西亚": "C",
        "cantabria": "S", "坎塔布里亚": "S",
        "navarra": "NA", "纳瓦拉": "NA",
        "la rioja": "LO", "拉里奥哈": "LO",
        "extremadura": "BA", "埃斯特雷马杜拉": "BA",
        "castilla y leon": "SA", "卡斯蒂利亚-莱昂": "SA",
        "castilla-la mancha": "AB", "卡斯蒂利亚-拉曼查": "AB",
        "aragon": "Z", "阿拉贡": "Z",
        "cataluna": "B", "cataluña": "B", "加泰罗尼亚": "B",
        "andalucia": "SE", "andalucía": "SE", "安达卢西亚": "SE",
        "canarias": "GC", "加那利": "GC",
        "baleares": "PM", "巴利阿里": "PM",
    },
    # Portugal — Shopify uses "PT-NN" codes
    "PT": {
        "lisbon": "PT-11", "lisboa": "PT-11", "里斯本": "PT-11",
        "porto": "PT-13", "波尔图": "PT-13",
        "braga": "PT-03", "布拉加": "PT-03",
        "coimbra": "PT-06", "科英布拉": "PT-06",
        "faro": "PT-08", "法鲁": "PT-08",
        "setubal": "PT-14", "setúbal": "PT-14", "塞图巴尔": "PT-14",
        "aveiro": "PT-01", "阿威罗": "PT-01",
        "leiria": "PT-10", "莱里亚": "PT-10",
        "viseu": "PT-18", "维塞乌": "PT-18",
        "evora": "PT-07", "évora": "PT-07", "埃武拉": "PT-07",
        "portalegre": "PT-12", "波塔莱格雷": "PT-12",
        "guarda": "PT-09", "瓜达": "PT-09",
        "castelo branco": "PT-05", "卡斯泰洛布兰科": "PT-05",
        "beja": "PT-02", "贝雅": "PT-02",
        "viana do castelo": "PT-16", "维阿纳杜卡斯特洛": "PT-16",
        "braganca": "PT-04", "bragança": "PT-04", "布拉干萨": "PT-04",
        "vila real": "PT-17", "雷阿尔城": "PT-17",
        "madeira": "PT-30", "马德拉": "PT-30",
        "azores": "PT-20", "açores": "PT-20", "亚速尔": "PT-20",
    },
}


def resolve_province_code(
    country_code: str,
    province_text: str,
    provinces: list[dict],
) -> str | None:
    """Resolve free-text province to Shopify province code.

    Order:
    1. Alias table (handles CJK and common abbreviations)
    2. Exact match against Shopify provinces[].code / name (case-insensitive)
    3. Containment match — only `key in name_lower` (customer input contains
       the full province name), AND only when len(key) >= 3. The reverse
       direction (`name_lower in key`) is intentionally NOT done: it lets the
       first province whose name happens to be a substring of a long user
       input win, which is wrong. Short keys (e.g. "ca", "ny") are also
       excluded — "ca" would match California, Cantabria, Catamarca alike.
       If multiple provinces match, return None (ambiguous) so the caller
       asks the customer to pick from a list.
    4. No match / ambiguous → return None (caller asks customer to pick from list)
    """
    key = (province_text or "").lower().strip()
    if not key:
        return None

    # 1. Alias
    country_aliases = PROVINCE_ALIASES.get(country_code.upper(), {})
    if key in country_aliases:
        return country_aliases[key]

    # 2. Exact match on Shopify provinces[].code or [].name
    for p in provinces:
        code = (p.get("code") or "").lower()
        name = (p.get("name") or "").lower()
        if key == code or key == name:
            return p.get("code")

    # 3. Containment (one-directional, with min-length and uniqueness guard)
    if len(key) >= 3:
        matches = [p for p in provinces if key in (p.get("name") or "").lower()]
        if len(matches) == 1:
            return matches[0].get("code")

    return None
