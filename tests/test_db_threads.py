"""여러 요청이 동시에 와도 DB 연결을 같이 쓰다 깨지지 않는다(확장 패널 hello + 진행 칩 + 화면)."""

from concurrent.futures import ThreadPoolExecutor

H = {"X-SJH": "1"}


def test_concurrent_requests_do_not_break_db(client):
    def hit(i):
        if i % 3 == 0:
            return client.get("/ext/hello?url=https://x.example/a", headers=H).status_code
        if i % 3 == 1:
            return client.get("/progress").status_code
        return client.get("/").status_code

    with ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(hit, range(150)))
    assert set(codes) == {200}


def test_each_thread_gets_its_own_connection(client):
    import threading
    db = client.app.state.db
    mine = db.conn()
    other = []
    t = threading.Thread(target=lambda: other.append(db.conn()))
    t.start()
    t.join()
    assert other[0] is not mine and db.conn() is mine
