"""Only newly approved companion manifests can opt in. Legacy posts never resume."""
PAUSED = False


def enabled(post: dict) -> bool:
    # The original pipeline reuses Instagram images. Keep that path disabled.
    # New companions run separately after both Instagram IDs are recorded.
    return False
