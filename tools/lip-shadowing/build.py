import json,re,sys
HERE=__import__('os').path.dirname(__import__('os').path.abspath(__file__))
sys.path.insert(0,HERE)
import cmudict
from data import S
d=cmudict.dict()
FUNC={'to','the','a','an','of','for','and','that','it','at','in','on','my','your','you','he','she','i','is','was','so','or','but','me','to','be','their','with','do','did','if','would','could','will','should'}
out=[]
for i,s in enumerate(S):
    toks=[]
    for m in re.finditer(r"[A-Za-z'*]+|[,.?!]",s['en']):
        t=m.group(0)
        if t in ',.?!':
            toks.append({'p':t}); continue
        clean=t.replace('*','')
        key=clean.lower()
        if key not in d: raise SystemExit('missing '+clean)
        toks.append({'w':clean,'s':1 if '*' in t else 0,'f':1 if key in FUNC and '*' not in t else 0,'ph':d[key][0]})
    out.append({'id':'s%d'%i,'g':s['g'],'ko':s['ko'],'mood':s['mood'],'tip':s['tip'],'t':toks})
js=json.dumps(out,ensure_ascii=False).replace('<','\\u003c')
html=open(HERE+'/template.html').read().replace('__DATA__',js)
open(HERE+'/index.html','w').write(html)
print('ok',len(out),len(html))
