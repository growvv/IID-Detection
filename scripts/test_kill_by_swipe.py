#!/usr/bin/env python3
"""Test script for kill_app_by_swipe functionality."""

import base64
import sys
import time
from io import BytesIO
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from phone_agent.hdc.device import kill_app_by_swipe
from phone_agent.hdc.screenshot import get_screenshot


def save_screenshot(screenshot, filename: str):
    """Save Screenshot object to file."""
    img_data = base64.b64decode(screenshot.base64_data)
    img = Image.open(BytesIO(img_data))
    img.save(filename)
    print(f"Saved: {filename}")


def main():
    device_id = sys.argv[1] if len(sys.argv) > 1 else None
    screen_width = int(sys.argv[2]) if len(sys.argv) > 2 else 1216
    screen_height = int(sys.argv[3]) if len(sys.argv) > 3 else 2688

    print(f"Testing kill_app_by_swipe with device_id={device_id}, screen={screen_width}x{screen_height}")

    # Take screenshot before
    print("Taking screenshot before...")
    screenshot_before = get_screenshot(device_id=device_id)
    save_screenshot(screenshot_before, "before_kill_swipe.png")

    # Execute kill_app_by_swipe
    print("Executing kill_app_by_swipe...")
    kill_app_by_swipe(device_id=device_id, screen_width=screen_width, screen_height=screen_height)

    time.sleep(1.0)

    # Take screenshot after
    print("Taking screenshot after...")
    screenshot_after = get_screenshot(device_id=device_id)
    save_screenshot(screenshot_after, "after_kill_swipe.png")

    print("Done. Check the screenshots to verify the result.")


if __name__ == "__main__":
    main()
