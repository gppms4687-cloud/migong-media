"""Account-level publication policy. Resume only on an explicit owner instruction."""

PAUSED = True


def enabled(post: dict) -> bool:
    return not PAUSED and post.get("threads", {}).get("enabled", True)
