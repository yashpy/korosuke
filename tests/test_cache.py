from korosuke.cache import Cache, hash_key


def test_roundtrip(tmp_path):
    c = Cache(tmp_path / "c.sqlite")
    k = hash_key("a", "b")
    assert c.get(k) is None
    c.set(k, {"x": [1, 2]})
    assert Cache(tmp_path / "c.sqlite").get(k) == {"x": [1, 2]}
    assert hash_key("ab", "") != hash_key("a", "b")
