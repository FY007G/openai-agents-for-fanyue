"""Unit tests for src/tools/_province_matcher.resolve_province_code."""
from src.tools._province_matcher import resolve_province_code

# Sample Shopify provinces[] for tests — drawn from your-shop's CN data
CN_PROVINCES = [
    {"code": "AH", "name": "Anhui"},
    {"code": "BJ", "name": "Beijing"},
    {"code": "GD", "name": "Guangdong"},
    {"code": "SH", "name": "Shanghai"},
    {"code": "ZJ", "name": "Zhejiang"},
]

JP_PROVINCES = [
    {"code": "JP-13", "name": "Tokyo"},
    {"code": "JP-27", "name": "Osaka"},
    {"code": "JP-01", "name": "Hokkaido"},
]

US_PROVINCES = [
    {"code": "CA", "name": "California"},
    {"code": "NY", "name": "New York"},
    {"code": "TX", "name": "Texas"},
    {"code": "WA", "name": "Washington"},
]

CN_PROVINCES_FULL = [
    {"code": "AH", "name": "Anhui"}, {"code": "BJ", "name": "Beijing"},
    {"code": "CQ", "name": "Chongqing"}, {"code": "FJ", "name": "Fujian"},
    {"code": "GS", "name": "Gansu"}, {"code": "GD", "name": "Guangdong"},
    {"code": "GX", "name": "Guangxi"}, {"code": "GZ", "name": "Guizhou"},
    {"code": "HI", "name": "Hainan"}, {"code": "HE", "name": "Hebei"},
    {"code": "HL", "name": "Heilongjiang"}, {"code": "HA", "name": "Henan"},
    {"code": "HB", "name": "Hubei"}, {"code": "HN", "name": "Hunan"},
    {"code": "NM", "name": "Inner Mongolia"}, {"code": "JS", "name": "Jiangsu"},
    {"code": "JX", "name": "Jiangxi"}, {"code": "JL", "name": "Jilin"},
    {"code": "LN", "name": "Liaoning"}, {"code": "NX", "name": "Ningxia"},
    {"code": "QH", "name": "Qinghai"}, {"code": "SN", "name": "Shaanxi"},
    {"code": "SD", "name": "Shandong"}, {"code": "SH", "name": "Shanghai"},
    {"code": "SX", "name": "Shanxi"}, {"code": "SC", "name": "Sichuan"},
    {"code": "TJ", "name": "Tianjin"}, {"code": "XJ", "name": "Xinjiang"},
    {"code": "YZ", "name": "Xizang"}, {"code": "YN", "name": "Yunnan"},
    {"code": "ZJ", "name": "Zhejiang"},
]


class TestAliasHit:
    """Order 1: alias table direct hit (CJK and abbreviations)."""

    def test_jp_cjk_alias(self):
        assert resolve_province_code("JP", "东京", JP_PROVINCES) == "JP-13"

    def test_jp_cjk_alias_full(self):
        assert resolve_province_code("JP", "東京都", JP_PROVINCES) == "JP-13"

    def test_jp_roman_alias(self):
        assert resolve_province_code("JP", "tokyo", JP_PROVINCES) == "JP-13"

    def test_us_abbreviation(self):
        assert resolve_province_code("US", "CA", US_PROVINCES) == "CA"

    def test_us_full_name_alias(self):
        assert resolve_province_code("US", "california", US_PROVINCES) == "CA"

    def test_es_cjk_alias(self):
        assert resolve_province_code("ES", "马德里", []) == "M"

    def test_pt_cjk_alias(self):
        assert resolve_province_code("PT", "里斯本", []) == "PT-11"


class TestExactMatch:
    """Order 2: exact match against Shopify provinces[].code or [].name."""

    def test_exact_code(self):
        assert resolve_province_code("CN", "GD", CN_PROVINCES) == "GD"

    def test_exact_name(self):
        assert resolve_province_code("CN", "Guangdong", CN_PROVINCES) == "GD"

    def test_exact_name_case_insensitive(self):
        assert resolve_province_code("CN", "GUANGDONG", CN_PROVINCES) == "GD"

    def test_exact_code_case_insensitive(self):
        assert resolve_province_code("CN", "gd", CN_PROVINCES) == "GD"


class TestContainmentMatch:
    """Order 3: one-directional containment, len(key) >= 3, unique match."""

    def test_containment_unique(self):
        # "cal" is in "California" only among US states in this sample
        # but len("cal") == 3 (passes min-length), and only California contains it
        assert resolve_province_code("US", "cal", US_PROVINCES) == "CA"

    def test_containment_short_key_rejected(self):
        # len < 3: short keys are excluded from containment matching to avoid
        # false positives like "ca" matching California/Cantabria/Catamarca.
        # Use a 2-char key that is NOT an exact code/name match — only a
        # containment candidate — to verify the guard fires.
        provinces = [
            {"code": "X1", "name": "California"},
            {"code": "X2", "name": "Catamarca"},
        ]
        # "li" is in "California" via containment but len("li") == 2 → rejected
        assert resolve_province_code("ZZ", "li", provinces) is None

    def test_containment_ambiguous_returns_none(self):
        provinces2 = [
            {"code": "X1", "name": "North Calabria"},
            {"code": "X2", "name": "South Calabria"},
        ]
        assert resolve_province_code("ZZ", "calabria", provinces2) is None


class TestNoMatch:
    """Order 4: no match → None."""

    def test_unknown_province(self):
        assert resolve_province_code("CN", "Atlantis", CN_PROVINCES) is None

    def test_empty_input(self):
        assert resolve_province_code("CN", "", CN_PROVINCES) is None

    def test_whitespace_input(self):
        assert resolve_province_code("CN", "   ", CN_PROVINCES) is None

    def test_country_with_no_aliases_falls_back_to_exact(self):
        # Germany has no alias entry; only Shopify name/code exact match works
        de_provinces = [{"code": "BY", "name": "Bavaria"}]
        assert resolve_province_code("DE", "Bavaria", de_provinces) == "BY"
        assert resolve_province_code("DE", "BY", de_provinces) == "BY"
        assert resolve_province_code("DE", "bavaria", de_provinces) == "BY"


class TestCnAlias:
    """CN alias table — covers CJK full names + English + 内蒙 short form.
    Verified against your-shop fixture (31 provinces)."""

    def test_cn_cjk_guangdong(self):
        assert resolve_province_code("CN", "广东", CN_PROVINCES_FULL) == "GD"

    def test_cn_cjk_beijing(self):
        assert resolve_province_code("CN", "北京", CN_PROVINCES_FULL) == "BJ"

    def test_cn_cjk_shanghai(self):
        assert resolve_province_code("CN", "上海", CN_PROVINCES_FULL) == "SH"

    def test_cn_english_guangdong(self):
        assert resolve_province_code("CN", "guangdong", CN_PROVINCES_FULL) == "GD"

    def test_cn_english_case_insensitive(self):
        assert resolve_province_code("CN", "GUANGDONG", CN_PROVINCES_FULL) == "GD"

    def test_cn_inner_mongolia_full_cjk(self):
        assert resolve_province_code("CN", "内蒙古", CN_PROVINCES_FULL) == "NM"

    def test_cn_inner_mongolia_short_cjk(self):
        # "内蒙" is the common short form for 内蒙古
        assert resolve_province_code("CN", "内蒙", CN_PROVINCES_FULL) == "NM"

    def test_cn_inner_mongolia_english(self):
        assert resolve_province_code("CN", "inner mongolia", CN_PROVINCES_FULL) == "NM"

    def test_cn_tibet_english(self):
        # Tibet → XZ in Shopify? No — your-shop fixture has YZ for Xizang.
        assert resolve_province_code("CN", "tibet", CN_PROVINCES_FULL) == "YZ"

    def test_cn_shaanxi_vs_shanxi(self):
        # Shaanxi (陕西, SN) vs Shanxi (山西, SX) — must not collide
        assert resolve_province_code("CN", "陕西", CN_PROVINCES_FULL) == "SN"
        assert resolve_province_code("CN", "山西", CN_PROVINCES_FULL) == "SX"
        assert resolve_province_code("CN", "shaanxi", CN_PROVINCES_FULL) == "SN"
        assert resolve_province_code("CN", "shanxi", CN_PROVINCES_FULL) == "SX"
