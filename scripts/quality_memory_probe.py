#!/usr/bin/env python3
"""Compare fixed-payload frame retention, canonical persistence and Python memory."""
import argparse
import gc
import hashlib
import json
from pathlib import Path
import sys
import time
import tracemalloc


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--output',type=Path,required=True);p.add_argument('--frames',type=int,default=3000)
    a=p.parse_args();sys.path.insert(0,str(a.source.resolve()))
    from PIL import Image
    from models.data_models import Rectangle,TextRegion
    from services.ocr_processor import OCRProcessor
    from scripts.p2_scan_benchmark import ReplayPipeline
    from services.scan_session import write_json,ScanSession
    engine=OCRProcessor();engine.ocr_engine=object()
    engine.detect_and_process_regions=lambda image:[(TextRegion('固定负载合成内容',Rectangle(15,20,150,24),.99),None)]
    pipe=ReplayPipeline(a.output,privacy='full-local',engine=engine)
    pipe.scan.optimize_screenshot_quality=lambda image:image
    pipe.scan.pre.preprocess_for_ocr=lambda image:image
    pipe.scene('fixed-load-probe','down')
    image=Image.new('RGB',(240,160),'white')
    tracemalloc.start();start=time.monotonic();pipe.scan.start_time=time.time();samples=[]
    for i in range(a.frames):
        pipe.capture(image)
        if i+1 in (200,a.frames):
            gc.collect();current,peak=tracemalloc.get_traced_memory()
            samples.append(dict(frames=i+1,python_retained_bytes=current,python_peak_bytes=peak,
                                retained_states=len(pipe.scan.scroll_history),
                                retained_images=sum(s.get('screenshot') is not None for s in pipe.scan.scroll_history),
                                canonical_messages=len(pipe.session.messages)))
    assert len(pipe.session.messages)==1
    assert pipe.verify_exports()==1
    restored=ScanSession(pipe.session.path)
    assert len(restored.messages)==1 and restored.state['frames']==a.frames
    statistics=pipe.scan.get_scroll_statistics()
    assert statistics['total_scrolls']==a.frames and statistics['total_messages']==a.frames
    pipe.session.finish('completed')
    result=dict(driver_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),scope='fixed_payload_fake_ocr_production_capture_and_persistence',frames=a.frames,
                elapsed_seconds=round(time.monotonic()-start,3),samples=samples,
                retained_growth_bytes=samples[-1]['python_retained_bytes']-samples[0]['python_retained_bytes'],
                final_statistics=statistics,canonical_journal_and_exports_verified=True,
                limitations=['Isolates Python frame metadata with one canonical message',
                             'Does not measure native OCR allocator growth or many-message index memory'])
    write_json(a.output/'memory.json',result);print(json.dumps(result),flush=True)

if __name__=='__main__':main()
