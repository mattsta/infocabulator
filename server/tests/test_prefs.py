"""M9.12 — the dashboard's theme is saved on the server and shared with the extension."""


def test_theme_saved_and_shared(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    headers = {"Authorization": f"Bearer {container.auth.token}"}
    assert client.get("/api/prefs", headers=headers).json() == {"theme": "original"}
    assert client.post("/ui/theme", data={"theme": "modern"}).json() == {"ok": True}
    assert client.get("/api/prefs", headers=headers).json() == {"theme": "modern"}
    assert client.post("/ui/theme", data={"theme": "nope"}).status_code == 400


def test_theme_needs_login(client):
    assert client.post("/ui/theme", data={"theme": "modern"}).status_code == 401
