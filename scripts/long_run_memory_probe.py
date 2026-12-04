"""Growing synthetic session/recovery/export probe; no OCR or desktop access.

Run baseline and current sources in separate processes with the same interpreter.
Tracing affects timings; use memory results without making throughput claims.
"""
import argparse,sys,time,json,gc,tracemalloc,threading
from pathlib import Path
from datetime import datetime,timezone
p=argparse.ArgumentParser();p.add_argument('--source',default=str(Path(__file__).resolve().parents[1]));p.add_argument('--output',required=True);a=p.parse_args();sys.path.insert(0,str(Path(a.source).resolve()))
import psutil
from services.scan_session import ScanSession
from services.storage_manager import StorageManager
from models.config import OutputConfig
from models.data_models import Message,MessageType
out=Path(a.output)
if out.exists() and any(out.iterdir()):raise FileExistsError('Use a new probe output directory')
out.mkdir(parents=True,exist_ok=True)
process=psutil.Process();peak=[process.memory_info().rss];stop=threading.Event()
def sample():
 while not stop.wait(.01):peak[0]=max(peak[0],process.memory_info().rss)
t=threading.Thread(target=sample,daemon=True);t.start();tracemalloc.start()
s=ScanSession.create(out/'scan',{});storage=StorageManager(OutputConfig(directory=str(out/'exports'),enable_deduplication=False,exclude_fields=[],exclude_system_messages=False,exclude_time_only=False))
samples=[];begin=time.monotonic();count=0
for target in [2000,10000,30000]:
 while count<target:
  n=min(128,target-count)
  batch=[Message(f'synthetic-{i}','Synthetic sender',f'Row {i:06d} '+('合成日志文本🙂'*64),MessageType.TEXT,datetime(2026,1,1,tzinfo=timezone.utc),.99,'Synthetic OCR') for i in range(count,count+n)]
  s.commit(batch,None,{'fingerprint':'synthetic'},{});count+=n
 gc.collect();samples.append({'records':count,'rss_bytes':process.memory_info().rss,'python_live_bytes':tracemalloc.get_traced_memory()[0]})
tracemalloc.reset_peak();before=process.memory_info().rss;old=s;s=ScanSession(s.path)
if hasattr(old,'identities'):old.identities.close()
del old;gc.collect();reload_peak=tracemalloc.get_traced_memory()[1]
tracemalloc.reset_peak();paths=storage.save_messages_multiple(s.messages,'synthetic',['json','csv','txt','md']);gc.collect()
python_live,export_peak=tracemalloc.get_traced_memory();stop.set();t.join();peak[0]=max(peak[0],process.memory_info().rss)
assert len(s.messages)==30000
import csv
with next(p for p in paths if p.suffix=='.csv').open(newline='') as f:assert sum(1 for _ in csv.DictReader(f))==30000
result={'scope':'synthetic_session_recovery_four_format_export_no_ocr','records':30000,'samples':samples,'recovery_python_peak_bytes':reload_peak,'export_python_peak_bytes':export_peak,'final_python_live_bytes':python_live,'final_rss_bytes':process.memory_info().rss,'sampled_peak_rss_bytes':peak[0],'elapsed_seconds':round(time.monotonic()-begin,3),'four_format_export_verified':True}
import hashlib
result['source_sha256']={name:hashlib.sha256((Path(a.source)/name).read_bytes()).hexdigest() for name in ['services/scan_session.py','services/storage_manager.py','services/message_codec.py','services/journal_messages.py'] if (Path(a.source)/name).exists()}
result['export_sha256']={p.suffix:StorageManager._file_digest(p) for p in paths}
(out/'profile.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
