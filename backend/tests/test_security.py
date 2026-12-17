"""脱敏边界测试：脱敏不能改写正常评测输入（长数字、版本号等）。"""
from app.security import mask_payload, mask_text


def test_phone_masked():
    assert mask_text("联系方式 13812345678 谢谢") == "联系方式 [PHONE] 谢谢"


def test_phone_inside_long_digits_not_masked():
    # 长数字串中间的 11 位不是手机号（如数学题、ID 串）
    text = "计算 12341381234567890 的结果"
    assert mask_text(text) == text


def test_version_number_not_masked_as_ip():
    text = "依赖版本 1.2.3.4 与 10.20.30.40x"
    assert mask_text(text) == text


def test_real_ip_masked():
    assert mask_text("来自 192.168.1.1 的请求") == "来自 [IP] 的请求"


def test_id_card_boundary():
    assert "[ID_CARD]" in mask_text("身份证 110101199003077891")
    text = "编号 91101011990030778912"  # 19 位数字串不误伤
    assert mask_text(text) == text


def test_api_key_masked():
    assert "[API_KEY]" in mask_text("key 是 sk-abcdefghijklmnop1234")


def test_mask_payload_recursive():
    out = mask_payload({"messages": [{"role": "user", "content": "打 13812345678"}],
                        "n": 42})
    assert out["messages"][0]["content"] == "打 [PHONE]"
    assert out["n"] == 42
