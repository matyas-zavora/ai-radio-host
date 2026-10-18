import threading

from radiohost.tts import CharBudget


def test_char_budget_counts_every_thread(tmp_path):
    budget = CharBudget(10_000, tmp_path / "usage.json")
    threads = [threading.Thread(target=lambda: [budget.add(1) for _ in range(50)]) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert budget._load()["chars"] == 400
