"""Makes the Map Exporter app icon at every size: gui/brand/icon.ico (+ PNGs) and the Store
assets in msix/Assets. The PA map mark on an olive tile with an amber export badge, so it
looks different from DZE Sync. Run: py -3 make_icons.py (needs Pillow and numpy)."""
from PIL import Image, ImageDraw, ImageFilter
import numpy as np, sys
import os
ROOT=os.path.dirname(os.path.abspath(__file__))  # tools/MapExporter/msix
SRC=os.path.join(ROOT,"..","..","dze-sync","msix","store-listing-logo-1080.png")
a=np.array(Image.open(SRC).convert("RGBA"))
a[(a[:,:,0]<14)&(a[:,:,1]<14)&(a[:,:,2]<14),3]=0
logo=Image.fromarray(a); logo=logo.crop(logo.getbbox())
# the whole folded map: every row above the gap before the words (row ~696 of 1080)
full=Image.fromarray(a)
alpha=np.array(full.split()[3]); filled=(alpha>0).sum(1); top=int(np.argmax(filled>0))
gap=top+int(np.argmax(filled[top:]==0))          # first empty row under the map
mark=full.crop((0,0,full.width,gap)); mark=mark.crop(mark.getbbox())
S=1024
def place(im, mwidth, badge, rim, margin):
    """The map as large as mwidth allows, nudged up-left until the badge touches only the tile."""
    d=ImageDraw.Draw(im)
    cx,cy,r=badge
    m=mark.copy(); m.thumbnail((int(S*mwidth),int(S*mwidth)),Image.LANCZOS)
    x=(S-m.width)//2; y=(S-m.height)//2
    yy,xx=np.mgrid[0:S,0:S]; disc=(xx-cx)**2+(yy-cy)**2<=(r+rim)**2
    while True:
        lay=np.zeros((S,S),bool); ma=np.array(m.split()[3])>0
        lay[y:y+m.height,x:x+m.width]=ma
        if not (lay&disc).any(): break
        assert x>margin or y>margin, 'map and badge overlap: make the map smaller'
        x=max(margin,x-6); y=max(margin,y-6)
    im.alpha_composite(m,(x,y))
    d.ellipse((cx-r-rim,cy-r-rim,cx+r+rim,cy+r+rim),fill=(15,17,20,255))
    d.ellipse((cx-r,cy-r,cx+r,cy+r),fill=(229,168,48,255))
    return d

def arrow(d,cx,cy,r,bar=True):
    ink=(15,17,20,255); w=int(r*0.22)
    d.line((cx,cy-int(r*0.55),cx,cy+int(r*0.15)),fill=ink,width=w)
    d.polygon([(cx-int(r*0.45),cy-int(r*0.08)),(cx+int(r*0.45),cy-int(r*0.08)),(cx,cy+int(r*0.42))],fill=ink)
    if bar: d.line((cx-int(r*0.55),cy+int(r*0.6),cx+int(r*0.55),cy+int(r*0.6)),fill=ink,width=int(w*0.8))

def tile(plated=True):
    im=Image.new("RGBA",(S,S),(0,0,0,0)); d=ImageDraw.Draw(im)
    if plated:
        d.rounded_rectangle((24,24,S-24,S-24),radius=210,fill=(74,88,40,255))
        d.rounded_rectangle((24,24,S-24,S-24),radius=210,outline=(229,168,48,255),width=28)
    cx,cy,r=int(S*0.765),int(S*0.765),int(S*0.175)
    d=place(im,0.70,(cx,cy,r),20,90); arrow(d,cx,cy,r)
    return im

plated=tile(True); unpl=tile(False)

def tile_small():
    im=Image.new("RGBA",(S,S),(0,0,0,0)); d=ImageDraw.Draw(im)
    d.rounded_rectangle((0,0,S,S),radius=200,fill=(74,88,40,255))
    cx,cy,r=int(S*0.75),int(S*0.75),int(S*0.23)
    d=place(im,0.80,(cx,cy,r),30,20); arrow(d,cx,cy,r,bar=False)
    return im

small=tile_small()
import os
def sized(s, plated=True):
    src = (small if s<=32 else plated and globals()['plated'] or unpl)
    if s<=32 and not plated: src=small
    return src.resize((s,s),Image.LANCZOS)
G=os.path.join(ROOT,"..","gui","brand"); A=os.path.join(ROOT,"Assets")
os.makedirs(A,exist_ok=True)
# .ico: each size drawn from the right master
ico_sizes=[16,20,24,32,40,48,64,128,256]
imgs=[sized(s) for s in ico_sizes]
imgs[-1].save(G+"/icon.ico", format="ICO", sizes=[(s,s) for s in ico_sizes], append_images=imgs[:-1])
sized(64).save(G+"/icon-64.png"); sized(256).save(G+"/icon-256.png")
for s in (16,24,32,48,256):
    sized(s).save(f"{A}/Square44x44Logo.targetsize-{s}.png")
    sized(s,False).save(f"{A}/Square44x44Logo.targetsize-{s}_altform-unplated.png")
sized(44).save(A+"/Square44x44Logo.png")
def pad(canvas, s):
    c=Image.new("RGBA",canvas,(0,0,0,0)); t=sized(s); c.alpha_composite(t,((canvas[0]-s)//2,(canvas[1]-s)//2)); return c
pad((150,150),110).save(A+"/Square150x150Logo.png")
pad((310,150),110).save(A+"/Wide310x150Logo.png")
sized(50).save(A+"/StoreLogo.png")
pad((1080,1080),900).save(os.path.dirname(A)+"/store-listing-logo-1080.png")
