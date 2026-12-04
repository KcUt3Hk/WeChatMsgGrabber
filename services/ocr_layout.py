"""Geometry-preserving OCR word layout and local duplicate suppression."""
import re
import unicodedata
from models.data_models import Rectangle,TextRegion


def text_rows(regions):
    groups=[]
    for region in sorted(regions,key=lambda r:(r.bounding_box.y,r.bounding_box.x)):
        r=region.bounding_box
        group=None
        for candidate in groups:
            if (region.container_box and candidate[0].container_box and
                region.container_id != candidate[0].container_id):
                continue
            last=candidate[-1].bounding_box
            overlap=max(0,min(r.y+r.height,last.y+last.height)-max(r.y,last.y))
            gap=r.x-(last.x+last.width)
            if (overlap>=.6*min(r.height,last.height) and
                abs((r.y+r.height/2)-(last.y+last.height/2))<=.4*max(r.height,last.height) and
                -min(r.width,last.width)*.5<=gap<=2*max(r.height,last.height)):
                group=candidate;break
        if group is None:groups.append([region])
        else:group.append(region)
    result=[]
    for group in groups:
        group.sort(key=lambda r:r.bounding_box.x)
        text=group[0].text
        for region in group[1:]:
            previous=text[-1:] or ' '
            first=region.text[:1] or ' '
            space=' ' if previous.isascii() and first.isascii() and previous.isalnum() and first.isalnum() else ''
            text+=space+region.text
        x=min(r.bounding_box.x for r in group);y=min(r.bounding_box.y for r in group)
        right=max(r.bounding_box.x+r.bounding_box.width for r in group)
        bottom=max(r.bounding_box.y+r.bounding_box.height for r in group)
        weights=[max(1,len(r.text)) for r in group]
        confidence=sum(r.confidence*w for r,w in zip(group,weights))/sum(weights)
        result.append(TextRegion(text,Rectangle(x,y,right-x,bottom-y),confidence,
                                 container_id=getattr(group[0],'container_id',None),
                                 container_box=group[0].container_box))
    return sorted(result,key=lambda r:(r.bounding_box.y,r.bounding_box.x))


def normalized(text):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',text or ''))


def unique_text_regions(regions):
    """Suppress only the same physical ink or its contained text fragment."""
    kept=[]
    for r in sorted(regions,key=lambda r:(-len(normalized(r.text)),-r.confidence)):
        a=r.bounding_box;text=normalized(r.text);duplicate=False
        for old in kept:
            b=old.bounding_box;other=normalized(old.text)
            inter=max(0,min(a.x+a.width,b.x+b.width)-max(a.x,b.x))*max(0,min(a.y+a.height,b.y+b.height)-max(a.y,b.y))
            small=max(1,min(a.width*a.height,b.width*b.height))
            if inter/small<.8:continue
            union=max(1,a.width*a.height+b.width*b.height-inter)
            if text==other and inter/union>=.5:
                duplicate=True;break
            # A cropped fragment can misread a glyph. Prefer a larger-context
            # reading only when it covers the same ink on the same baseline.
            # Equal-size digit conflicts remain independent observations.
            same_line = abs((a.y+a.height/2)-(b.y+b.height/2)) <= .35*max(a.height,b.height)
            if (text and same_line and inter/max(1,a.width*a.height) >= .9 and
                len(other) >= max(len(text)*1.5,len(text)+2) and b.width >= a.width*1.4 and
                .5 <= a.height/max(1,b.height) <= 2 and old.confidence+.1 >= r.confidence):
                duplicate=True;break
            if (text and text in other and len(text)<len(other) and
                inter/max(1,a.width*a.height)>=.8 and .5<=a.height/max(1,b.height)<=2):
                duplicate=True;break
        if not duplicate:kept.append(r)
    return sorted(kept,key=lambda r:(r.bounding_box.y,r.bounding_box.x))


def merge_crop_candidates(rectangles):
    """Combine overlapping views of ink and neighboring words on one line."""
    result=[]
    for original in rectangles:
        box=Rectangle(original.x,original.y,original.width,original.height)
        if box.width<=0 or box.height<=0:continue
        changed=True
        while changed:
            changed=False
            for i,other in enumerate(result):
                overlap_y=max(0,min(box.y+box.height,other.y+other.height)-max(box.y,other.y))
                overlap_x=max(0,min(box.x+box.width,other.x+other.width)-max(box.x,other.x))
                inter=overlap_x*overlap_y
                smaller=max(1,min(box.width*box.height,other.width*other.height))
                union=box.width*box.height+other.width*other.height-inter
                gap=max(box.x,other.x)-min(box.x+box.width,other.x+other.width)
                same_line=(overlap_y>=.6*min(box.height,other.height) and
                           abs(box.y+box.height/2-other.y-other.height/2)<=.4*max(box.height,other.height) and
                           gap<=max(box.height,other.height))
                if inter/smaller>=.75 or inter/max(1,union)>=.35 or same_line:
                    left=min(box.x,other.x);top=min(box.y,other.y)
                    right=max(box.x+box.width,other.x+other.width)
                    bottom=max(box.y+box.height,other.y+other.height)
                    box=Rectangle(left,top,right-left,bottom-top)
                    result.pop(i);changed=True;break
        result.append(box)
    return sorted(result,key=lambda b:(b.y,b.x))


def text_containers(image):
    """Find flat, bounded chat bubbles without inferring their text or identity."""
    import cv2
    import numpy as np
    gray=np.asarray(image.convert('L'))
    h,w=gray.shape
    background=float(np.median([gray[0,0],gray[0,-1],gray[-1,0],gray[-1,-1]]))
    histogram=np.bincount(gray.ravel(),minlength=256)
    levels=[];result=[]
    for value in np.argsort(histogram)[::-1]:
        value=int(value)
        if histogram[value]<200 or abs(value-background)<=10:continue
        if any(abs(value-old)<=10 for old in levels):continue
        levels.append(value)
        mask=(np.abs(gray.astype('int16')-value)<=4).astype('uint8')
        count,_,stats,_=cv2.connectedComponentsWithStats(mask,8)
        for x,y,bw,bh,area in stats[1:]:
            if (20<=bw<=w*.58 and 24<=bh<=h*.55 and area>=200 and
                area/max(1,bw*bh)>=.6):
                result.append(Rectangle(int(x),int(y),int(bw),int(bh)))
        if len(levels)>=6:break
    return result


def bind_text_containers(regions,containers):
    for region in regions:
        a=region.bounding_box
        candidates=[]
        for b in containers:
            inter=max(0,min(a.x+a.width,b.x+b.width)-max(a.x,b.x))*max(0,min(a.y+a.height,b.y+b.height)-max(a.y,b.y))
            if inter/max(1,a.width*a.height)>=.8 and b.width*b.height>=a.width*a.height*1.1:
                candidates.append(b)
        if candidates:
            box=min(candidates,key=lambda b:b.width*b.height)
            region.container_box=box
            region.container_id=f'bubble:{box.x}:{box.y}:{box.width}:{box.height}'
    return regions


def layout_on_source(regions,source):
    """Use source pixels for message boundaries; enhanced pixels only for OCR."""
    text=[];other=[]
    for region in regions:
        if region.type=='text' and region.text.strip():
            if region.container_box:
                region.container_box=None
                if (region.container_id or '').startswith('bubble:'):
                    region.container_id=None
            text.append(region)
        else:other.append(region)
    text=bind_text_containers(unique_text_regions(text),text_containers(source))
    return sorted(text_rows(text)+other,key=lambda r:(r.bounding_box.y,r.bounding_box.x))
