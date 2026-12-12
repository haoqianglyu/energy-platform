"""部署前后核对：各站 /api/latest 的测点数、GOOD 数、最新时间（REVIEW 12.3 第 6 条）。"""
import sys, time
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from kd import Client
c = Client("admin", "keduyun-admin")
now = time.time()
for st in sys.argv[1:] or ["st-lab-01", "st-demo-01", "st-demo-02", "st-demo-03", "st-chiller-01", "st-543724ea"]:
    r = c.get(f"/api/latest?station_id={st}")
    pts = r.get("points") if isinstance(r, dict) else r
    if isinstance(pts, dict):
        pts = list(pts.values())
    good = [p for p in pts if p.get("quality") == "GOOD"]
    ts = [p.get("ts") or p.get("time") for p in pts if p.get("ts") or p.get("time")]
    newest = max(ts) if ts else None
    print(f"{st}: 测点 {len(pts)}，GOOD {len(good)}，最新 {newest}")
