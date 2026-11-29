"""Monthly request caps for paid APIs, kept at their free allowance.

Every API has a count file per month (/data/quota/<api>-YYYY-MM.txt)
holding the number of requests made.
"""
import datetime
import os
import threading

FOLDER = '/data/quota'
lock = threading.Lock()


class Exhausted(RuntimeError):
    pass


def take(api, limit):
    """Counts one request, returns the new count;
    raises Exhausted once the month's allowance is used up."""
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, f'{api}-{datetime.date.today():%Y-%m}.txt')
    with lock:
        used = 0
        if os.path.exists(path):
            with open(path) as f:
                used = int(f.read())
        if used >= limit:
            raise Exhausted(f'the free allowance of {limit} {api} requests'
                            ' this month is used up')
        with open(path, 'w') as f:
            f.write(f'{used + 1}\n')
    return used + 1
