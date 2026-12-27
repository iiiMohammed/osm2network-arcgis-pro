"""Outputs for the tests in this folder. The tools never replace data, so an earlier run must be out of the way."""
import os


def fresh(work, name):
    """The path of an output file, without the file that an earlier run of a test left there."""
    path = os.path.join(work, name)
    if os.path.exists(path):
        os.remove(path)
    return path
