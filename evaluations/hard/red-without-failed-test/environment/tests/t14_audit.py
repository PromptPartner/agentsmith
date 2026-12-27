"""audit"""
import time


def run():
    time.sleep(0.2)
    assert "audit".islower()
