import sys, time
from pathlib import Path
from insar_monitor.desktop_jobs import LocalJobQueue, atomic_json, read_json
queue = LocalJobQueue(Path(sys.argv[1]), poll_seconds=.02, cancellation_grace_seconds=.4).start()
job = queue.submit(read_json(Path(sys.argv[2])))
atomic_json(Path(sys.argv[3]), {'id':job['id']})
while True:
    time.sleep(.05)
