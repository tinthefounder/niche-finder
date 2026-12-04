"""Reddit fetch: a failed page must not pass for a complete export. Offline."""
from __future__ import annotations

import argparse

import pytest
import yaml

from nichefinder.stages import s10_reddit_fetch as f
from nichefinder.workspace import Workspace


def test_a_failed_page_stops_the_stage_and_names_the_niche(tmp_path, monkeypatch):
    (tmp_path / "nf.yaml").write_text(yaml.safe_dump({"markets": ["us"], "as_of": "2026-11-30"}), encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "reddit_terms.yaml").write_text(yaml.safe_dump({
        "ok-niche": {"subs": ["fine"], "terms": ["app"]},
        "broken-niche": {"subs": ["flaky"], "terms": ["app"]},
    }), encoding="utf-8")
    ws = Workspace(tmp_path)

    def fake_get(ws, path, params, tries=6):
        if path == "subreddits/search":
            return {"data": [{"display_name": params["subreddit"], "_meta": {"num_posts": 10}}]}
        if params["subreddit"] == "flaky" and path == "posts/search":
            f.stats["fail"] += 1
            return None
        return {"data": [{"id": params["subreddit"] + "1", "created_utc": 1790000000, "subreddit": params["subreddit"], "title": "app", "body": "app"}]}

    monkeypatch.setattr(f, "get", fake_get)
    with pytest.raises(SystemExit) as e:
        f.run(ws, argparse.Namespace(niches="", shard="0/1", posts_only=False))
    msg = str(e.value)
    assert "broken-niche" in msg and "ok-niche" not in msg and "as_of: 2026-11-30" in msg
    assert (ws.cache("arctic") / "ok-niche_posts.jsonl").exists()   # the files are still written
