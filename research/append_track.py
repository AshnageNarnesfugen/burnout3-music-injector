import sys,struct,mmap,os
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import portable_iso as p, eatrax as ee
from core.rws import parse_rws_tracks
from core.audio import probe_metadata
# uso: limpia.iso vieja.iso salida.iso cancion.flac [...]   -> agrega al final
#      limpia.iso vieja.iso salida.iso 15=cancion.m4a [...] -> reemplaza el audio de la pista 15 (conserva el titulo)
import re
clean,old,out,*songs=sys.argv[1:]; assert songs
assert not os.path.exists(out)
b=mmap.mmap(os.open(old,os.O_RDONLY),0,prot=mmap.PROT_READ)
_,pr=p._detect_profile(b); _,l,_s=p.find_record(b,pr['elf']); e=l*2048
n=struct.unpack_from('<I',b,e+ee._fo(pr['count_va']))[0]
_,gl,gs=p.find_record(b,pr['globalus'][0]); g=b[gl*2048:gl*2048+gs]; t=struct.unpack_from('<I',g,12)[0]
def st(i):
    o=struct.unpack_from('<I',g,t+4*i)[0]; x=o
    while g[x:x+2]!=b'\0\0': x+=2
    return g[o:x].decode('utf-16-le')
audio={}; slots=[]
for f in range((n-1)//22+1):
    _,fl,fs=p.find_record(b,f'/TRACKS/_EATRAX{f}.RWS'); r=b[fl*2048:fl*2048+fs]
    for i,(o,s) in enumerate(parse_rws_tracks(r)[0]):
        k=f*22+i
        if k<n: audio[f'reuse:{k}']=(fl*2048+o,s); assert o+s<=fs
for k in range(n):
    m=struct.unpack_from('<6I',b,e+ee._fo(p.CAVE)+24*k); ti,al,ar=(st(x) for x in m[2:5])
    slots.append(dict(song=f'reuse:{k}',title=ti,album=al,artist=ar))
for a in songs:
    m=re.match(r'(\d+)=(.+)',a)
    if m: assert 1<=int(m[1])<=n; slots[int(m[1])-1]['song']=m[2]; assert os.path.isfile(m[2])
    else: ti,ar,al=probe_metadata(a); slots.append(dict(song=a,title=ti,artist=ar,album=al))
enc=ee._encode_full; ee._encode_full=lambda s,*a:(b[audio[s][0]:sum(audio[s])],audio[s][1]) if s in audio else enc(s,*a)
old_names={(s['title'],s['artist'],s['album']) for s in slots[:n]}; rom=ee.romanize_song   # los ya horneados no se tocan
ee.romanize_song=lambda ti,ar='',al='',ja=False: (ti,ar,al) if (ti,ar,al) in old_names else rom(ti,ar,al,ja)
p.build_portable_iso(clean,out,slots,log=lambda s: print(s) if 'reuse:' not in s else None)
