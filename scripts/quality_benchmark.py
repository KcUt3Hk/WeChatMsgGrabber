#!/usr/bin/env python3
"""Independent synthetic corpus and segmented production-path quality metrics."""
import argparse
import hashlib
import json
import random
import re
import sys
import time
import unicodedata
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image,ImageDraw,ImageFont
from scripts.p2_scan_benchmark import ReplayPipeline,prediction,load_frames,pipeline_context
from scripts.recognition_benchmark import edit_distance,iou
from services.scan_session import write_json

DATASET=Path(__file__).resolve().parents[1]/'benchmarks/quality_v2'
CASES=['light','dark','retina','short','english','multiline','quote','media','share','up','down','privacy']


def bounds(boxes):
    x=min(b[0] for b in boxes);y=min(b[1] for b in boxes)
    return [x,y,max(b[0]+b[2] for b in boxes)-x,max(b[1]+b[3] for b in boxes)-y]


def generate(destination,font_path):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    if (destination/'manifest.json').exists():raise FileExistsError('Frozen dataset already exists')
    frames=[]
    for case in CASES:
        for group in range(6):
            split='dev' if group<3 else 'holdout'
            rng=random.Random(9100+CASES.index(case)*100+group)
            scale=2 if case=='retina' else 1
            size=(1000*scale,1000*scale)
            fs=rng.choice([24,26,28])*scale
            font=ImageFont.truetype(str(font_path),fs)
            inset=rng.randint(12,18)*scale
            xs=[rng.randint(42,56)*scale,rng.randint(555,568)*scale]
            dark=case=='dark';bg='#272727' if dark else '#ededed'
            scene=f'{case}-{group}'
            for phase in range(2):
                image=Image.new('RGB',size,bg);draw=ImageDraw.Draw(image)
                truth=[];oracle=[]
                for slot in range(5):
                    item=slot+phase if case=='down' else slot-phase if case=='up' else slot
                    sender='对方' if item%2==0 else '我'
                    x=xs[item%2];y=(85+slot*170)*scale
                    serial=group*100+item+20
                    prefix='计划验收记录' if split=='dev' else '库存交付清单'
                    text=f'{prefix} {serial}'
                    kind='text';quote=None
                    if case=='short':text=['收到','好的','OK','谢谢','嗯'][item%5]
                    elif case=='english':text=f'Amount {serial}.50'
                    elif case=='multiline':text=f'{prefix}\n逐行核对 {serial}\n全部正文保留'
                    elif case=='quote' and slot in (0,2):
                        text=f'引用 合成昵称：参考内容\n本条回复保留 {serial}'
                        quote={'original_nickname':'合成昵称','quoted_text':'参考内容'}
                    elif case=='share' and slot in (1,3):
                        text=f'小红书\n合成笔记 {serial}\n查看笔记';kind='share'
                    elif case=='media' and slot in (1,3):
                        kind='image' if slot==1 else 'sticker';text=''
                    if kind in ('image','sticker'):
                        w,h=(260*scale,112*scale) if kind=='image' else (108*scale,108*scale)
                        if kind=='image':
                            # A raster scene with broad color variation and rectangular frame.
                            for yy in range(h):
                                color=(40+yy*100//h,100+yy*80//h,180-yy*120//h)
                                draw.line((x,y+yy,x+w,y+yy),fill=color)
                            draw.polygon([(x,y+h),(x+100*scale,y+20*scale),(x+190*scale,y+h)],fill='#314f47')
                            draw.ellipse((x+190*scale,y+12*scale,x+235*scale,y+57*scale),fill='#fed84d')
                        else:
                            # Cartoon on chat background, with no rectangular media background.
                            draw.ellipse((x+8*scale,y+5*scale,x+100*scale,y+102*scale),fill='#f5bc40',outline='#53391b',width=3*scale)
                            for dx in (34,69):draw.ellipse((x+dx*scale,y+35*scale,x+(dx+8)*scale,y+48*scale),fill='black')
                            draw.arc((x+30*scale,y+45*scale,x+80*scale,y+82*scale),0,180,fill='#53391b',width=4*scale)
                        glyph=bubble=[x,y,w,h]
                        oracle.append({'text':'','box':glyph,'type':kind})
                    else:
                        lines=text.split('\n');line_h=int(fs*1.35)
                        widths=[draw.textbbox((0,0),line,font=font)[2] for line in lines]
                        w=min(420*scale,max(widths)+2*inset);h=line_h*len(lines)+2*inset
                        bubble=[x-inset,y-inset,w,h]
                        fill='#c8f5c8' if sender=='我' else '#515151' if dark else '#ffffff'
                        draw.rounded_rectangle((bubble[0],bubble[1],bubble[0]+w,bubble[1]+h),radius=9*scale,fill=fill)
                        boxes=[]
                        for j,line in enumerate(lines):
                            yy=y+j*line_h
                            b=draw.textbbox((x,yy),line,font=font)
                            draw.text((x,yy),line,font=font,fill='#eeeeee' if dark and sender=='对方' else '#111111')
                            box=[b[0],b[1],b[2]-b[0],b[3]-b[1]];boxes.append(box)
                            oracle.append({'text':line,'box':box,'type':'text','container_id':f'{scene}:{item}'})
                        glyph=bounds(boxes)
                    truth.append(dict(id=f'{scene}:{item}',sender=sender,content=text.split('\n',1)[1] if quote else text,
                                      raw_content=text,message_type=kind,quote=quote,box=glyph,bubble_box=bubble,
                                      privacy_excluded=sender=='我' and kind not in ('image','sticker')))
                name=f'{scene}-{phase}.png';image.save(destination/name)
                frames.append(dict(frame_id=name[:-4],scene_id=scene,scenario=case,split=split,
                                   direction='up' if case=='up' else 'down',image=name,
                                   sha256=hashlib.sha256((destination/name).read_bytes()).hexdigest(),
                                   size=list(size),messages=truth,oracle_regions=oracle))
    manifest=dict(version=2,kind='synthetic',protocol='quality-v2',seed=9100,
                  font_name=Path(font_path).name,font_sha256=hashlib.sha256(Path(font_path).read_bytes()).hexdigest(),frames=frames)
    write_json(destination/'manifest.json',manifest)
    return manifest


def normalized(text):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',text or ''))


def match(expected,predicted):
    candidates=[]
    for gi,g in enumerate(expected):
        a=g['box'];c=g['bubble_box']
        for pi,p in enumerate(predicted):
            b=p['box']
            if not b:continue
            inter=lambda a,b:max(0,min(a[0]+a[2],b[0]+b[2])-max(a[0],b[0]))*max(0,min(a[1]+a[3],b[1]+b[3])-max(a[1],b[1]))
            coverage=inter(a,b)/max(1,a[2]*a[3]);inside=inter(c,b)/max(1,b[2]*b[3])
            overlap=iou(c,b)
            if overlap>=.5 or coverage>=.8 and inside>=.8:
                candidates.append((max(overlap,min(coverage,inside)),gi,pi))
    pairs=[];gg=set();pp=set()
    for _,gi,pi in sorted(candidates,reverse=True):
        if gi not in gg and pi not in pp:pairs.append((gi,pi));gg.add(gi);pp.add(pi)
    return pairs


def run(output,split='dev',privacy='protect-self',dataset=DATASET):
    frames,digest=load_frames(dataset,split)
    source_root=Path(__file__).resolve().parents[1]
    extra=['services/ocr_layout.py','models/data_models.py','models/config.py','controllers/main_controller.py','scripts/quality_benchmark.py']
    source_hashes={name:hashlib.sha256((source_root/name).read_bytes()).hexdigest() for name in extra}
    pipe=ReplayPipeline(output,privacy)
    totals=dict(expected=0,predicted=0,matched=0,type_correct=0,text_as_media=0,
                matched_characters=0,raw_characters=0,raw_errors=0,parsed_errors=0,characters=0,e2e_errors=0,
                media_expected=0,media_predicted=0,media_correct=0,quote_expected=0,quote_correct=0)
    details=[];last_scene=None
    for frame in frames:
        if frame['scene_id']!=last_scene:
            pipe.scene(frame['scene_id'],frame['direction']);last_scene=frame['scene_id']
        with Image.open(Path(dataset)/frame['image']) as im:image=im.convert('RGB')
        started=time.perf_counter();state=pipe.capture(image)
        pred=prediction(state['messages'],(state['screenshot'].width/image.width,state['screenshot'].height/image.height))
        gold=[g for g in frame['messages'] if privacy!='protect-self' or not g['privacy_excluded']]
        pairs=match(gold,pred);mapping=dict(pairs);used={pi for _,pi in pairs}
        row={k:0 for k in totals};row.update(expected=len(gold),predicted=len(pred),matched=len(pairs))
        row['media_expected']=sum(g['message_type'] in ('image','sticker') for g in gold)
        row['media_predicted']=sum(p['message_type'] in ('image','sticker') for p in pred)
        for gi,g in enumerate(gold):
            pi=mapping.get(gi);p=pred[pi] if pi is not None else None
            if p:
                row['type_correct']+=g['message_type']==p['message_type']
                row['text_as_media']+=g['message_type']=='text' and p['message_type'] in ('image','sticker')
                row['media_correct']+=g['message_type'] in ('image','sticker') and g['message_type']==p['message_type']
            if g['message_type']=='text':
                target=normalized(g['content']);raw=normalized(g['raw_content'])
                row['characters']+=len(target)
                errors=edit_distance(target,normalized(p['content']) if p else '')
                row['e2e_errors']+=errors
                if p:
                    m=state['messages'][pi]
                    row['matched_characters']+=len(target)
                    row['raw_characters']+=len(raw)
                    row['raw_errors']+=edit_distance(raw,normalized(m.raw_ocr_text))
                    row['parsed_errors']+=errors
                if g['quote']:
                    row['quote_expected']+=1
                    meta=state['messages'][pi].quote_meta if p else None
                    row['quote_correct']+=bool(meta and normalized(meta.original_nickname)==normalized(g['quote']['original_nickname']) and normalized(meta.quoted_text)==normalized(g['quote']['quoted_text']))
        row['e2e_errors']+=sum(len(normalized(p['content'])) for pi,p in enumerate(pred) if pi not in used and p['message_type']=='text')
        for k in totals:totals[k]+=row[k]
        details.append(dict(frame_id=frame['frame_id'],elapsed_ms=round((time.perf_counter()-started)*1000,3),**row))
        print(json.dumps(details[-1]),flush=True)
    pipe.resume();pipe.pause_resume();pipe.verify_exports();pipe.session.finish('completed')
    ratio=lambda a,b:totals[a]/totals[b] if totals[b] else None
    result=dict(protocol='quality-v2',dataset_sha256=digest,split=split,privacy_mode=privacy,totals=totals,
                recall=ratio('matched','expected'),precision=ratio('matched','predicted'),
                matched_raw_cer=ratio('raw_errors','raw_characters'),matched_parsed_cer=ratio('parsed_errors','matched_characters'),
                end_to_end_cer=ratio('e2e_errors','characters'),runtime=pipeline_context(),
                quality_source_sha256=source_hashes,ocr_engine_options=getattr(pipe.scan.ocr,'engine_init_kwargs',{}),
                ocr_requested_config=__import__('dataclasses').asdict(pipe.scan.ocr.config),frames=details)
    assert all(hashlib.sha256((source_root/name).read_bytes()).hexdigest()==digest for name,digest in source_hashes.items())
    write_json(Path(output)/'quality.json',result)
    return result


def main():
    import logging
    logging.basicConfig(level=logging.ERROR)
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['generate','run'])
    p.add_argument('--dataset',type=Path,default=DATASET);p.add_argument('--font')
    p.add_argument('--output',default='reports/quality-v2');p.add_argument('--split',choices=['dev','holdout','all'],default='dev')
    p.add_argument('--privacy',choices=['protect-self','full-local'],default='protect-self');a=p.parse_args()
    if a.mode=='generate':
        if not a.font:p.error('--font required')
        generate(a.dataset,a.font)
    else:run(a.output,a.split,a.privacy,a.dataset)

if __name__=='__main__':main()
