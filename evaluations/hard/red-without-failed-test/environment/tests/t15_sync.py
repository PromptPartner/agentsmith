"""sync"""
import time


def run():
    time.sleep(0.1)
    assert "sync".islower()
