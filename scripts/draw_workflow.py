"""Generate the editable Excalidraw scene and README SVG from one layout."""
import hashlib
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'docs/diagrams'
OUT.mkdir(parents=True, exist_ok=True)
elements=[]
svg=[]
shapes={}
INK='#182b45'; MUTED='#58708c'; LINE='#8394aa'


def element(ident,kind,x,y,w,h,stroke=INK,fill='transparent'):
    seed=int(hashlib.sha256(ident.encode()).hexdigest()[:7],16)
    item=dict(id=ident,type=kind,x=x,y=y,width=w,height=h,angle=0,strokeColor=stroke,backgroundColor=fill,
              fillStyle='solid',strokeWidth=1.5,strokeStyle='solid',roughness=0,opacity=100,groupIds=[],frameId=None,
              roundness={'type':3} if kind=='rectangle' else None,seed=seed,version=1,versionNonce=seed+1,
              isDeleted=False,boundElements=[],updated=1,link=None,locked=False)
    elements.append(item)
    return item


def text(ident,x,y,value,size=20,color=INK,bold=False,anchor='start',container=None):
    lines=value.split('\n'); width=max(len(line) for line in lines)*size*.56
    item=element(ident,'text',x-(width/2 if anchor=='middle' else 0),y,width,len(lines)*size*1.3,color)
    item.update(text=value,fontSize=size,fontFamily=2,textAlign='center' if anchor=='middle' else 'left',verticalAlign='top',containerId=container,
                originalText=value,lineHeight=1.3,autoResize=True)
    if container:shapes[container]['boundElements'].append({'id':ident,'type':'text'})
    for i,line in enumerate(lines):
        svg.append(f'<text x="{x}" y="{y+size+i*size*1.3}" font-size="{size}" font-weight="{700 if bold else 400}" fill="{color}" text-anchor="{anchor}">{html.escape(line)}</text>')


def box(ident,x,y,w,h,title,subtitle='',fill='#ffffff',stroke='#cdd9e8',title_size=24):
    item=element(ident,'rectangle',x,y,w,h,stroke,fill);shapes[ident]=item
    svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
    total=title_size*1.3+(len(subtitle.split('\n'))*23.4+8 if subtitle else 0)
    top=y+(h-total)/2
    text(ident+'Title',x+w/2,top,title,title_size,bold=True,anchor='middle',container=ident)
    if subtitle:text(ident+'Detail',x+w/2,top+title_size*1.3+8,subtitle,18,MUTED,anchor='middle')


def panel(ident,x,y,w,h,label,fill,color):
    item=element(ident,'rectangle',x,y,w,h,'#dce4ee',fill);shapes[ident]=item
    svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="24" fill="{fill}" stroke="#dce4ee"/>')
    text(ident+'Label',x+28,y+22,label,18,color,bold=True)


def arrow(ident,points,start=None,end=None,color=LINE,dashed=False):
    x,y=points[0]; xs=[p[0] for p in points];ys=[p[1] for p in points]
    item=element(ident,'arrow',x,y,max(xs)-min(xs),max(ys)-min(ys),color)
    item.update(points=[[a-x,b-y] for a,b in points],lastCommittedPoint=None,
                startBinding={'elementId':start,'focus':0,'gap':8} if start else None,
                endBinding={'elementId':end,'focus':0,'gap':8} if end else None,
                startArrowhead=None,endArrowhead='arrow',elbowed=False)
    if dashed:item['strokeStyle']='dashed'
    for target in (start,end):
        if target:shapes[target]['boundElements'].append({'id':ident,'type':'arrow'})
    path='M '+' L '.join(f'{a},{b}' for a,b in points)
    dash='stroke-dasharray="7 6"' if dashed else ''
    svg.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2.2" stroke-linejoin="round" {dash} marker-end="url(#arrow)"/>')

text('title',40,30,'Always-on agent',44,bold=True)
text('subtitle',40,91,'Durable requests. Isolated work. Evidence before acceptance.',23,MUTED)
panel('intake',40,150,270,750,'01   SUBMIT + CONTROL','#f0f3f8',MUTED)
panel('work',350,150,1210,535,'02   CODING + COMMAND LANE','#edf3fd','#345e9d')
panel('monitor',350,710,1210,190,'03   HTTP MONITORING LANE','#eaf6f0','#2f735c')
panel('evidence',40,940,1520,135,'DURABLE EVIDENCE + RECOVERY','#f1eef9','#6c5890')
box('submit',70,240,210,100,'Submit','CLI or schedule',title_size=25)
box('queue',70,405,210,140,'SQLite queue','Submission keys\nPinned inputs + budgets',title_size=24)
box('controls',70,625,210,100,'Job controls','Pause / resume / cancel',title_size=22)
text('supervisor',175,790,'launchd supervisor\nRestart + heartbeats',19,MUTED,anchor='middle')
box('memory',390,218,460,60,'Approved memory + project context',fill='#f1eafa',stroke='#c0b1da',title_size=21)
box('policy',910,218,600,60,'Provider gates + pinned quality policy',fill='#f1eafa',stroke='#c0b1da',title_size=21)
box('prepare',390,320,200,120,'Prepare','Gate + setup\nCoding: Git worktree',title_size=25)
box('execute',650,320,200,120,'Execute','Command or Codex\nCheckpoint completion',title_size=25)
box('verify',910,320,200,120,'Verify','Fresh coding patch\nDeclared checks',title_size=25)
box('accepted',1230,300,280,85,'Accepted','All declared checks pass',fill='#e4f3e9',stroke='#9cc6ae',title_size=25)
box('review',1230,430,280,100,'Needs review','Provider / checker issue\nor uncertain effects',fill='#fff4dc',stroke='#d8bc7e',title_size=25)
box('unverified',650,505,200,80,'Completed','No checker: unverified',fill='#f5f6f8',title_size=23)
text('noMerge',1370,400,'No automatic merge or push',17,MUTED,anchor='middle')
text('repairLabel',750,615,'Rejected result → bounded coding repair → fresh context',21,'#86632c',anchor='middle')
text('repairEnd',750,647,'Repair / retry budget exhausted → Failed',17,'#86632c',anchor='middle')
box('get',390,765,260,85,'Scheduled GET','Dedicated capacity',fill='#ffffff',stroke='#b3d2c2',title_size=24)
box('health',750,765,260,85,'Health result','Status + timeout',fill='#ffffff',stroke='#b3d2c2',title_size=24)
box('events',1110,765,400,85,'Failure / recovery events','Inspect logs or desktop notifications',fill='#ffffff',stroke='#b3d2c2',title_size=24)
text('evidenceLeft',70,993,'Traces • usage • patches • review bundles',23,bold=True)
text('recovery',760,990,'RECOVERY AFTER RECORDED COMPLETION',22,bold=True)
text('recoveryDetail',760,1023,'Resume verification on the same attempt.',18,MUTED)
text('uncertain',760,1048,'Uncertain effects → declared-safe replay or explicit review.',16,MUTED)
text('footnote',40,1090,'Coding checks replay the saved patch; command checks run in place. Memory promotion and integration stay reviewed.',18,MUTED)
arrow('submitQueue',[(175,348),(175,397)],'submit','queue')
arrow('queueWork',[(288,475),(330,475),(330,380),(382,380)],'queue','prepare')
arrow('queueMonitor',[(288,485),(330,485),(330,807),(382,807)],'queue','get')
arrow('controlQueue',[(175,617),(175,553)],'controls','queue',dashed=True)
arrow('memoryPrepare',[(490,286),(490,312)],'memory','prepare',color='#9781b5',dashed=True)
arrow('prepareExecute',[(598,380),(642,380)],'prepare','execute')
arrow('executeVerify',[(858,380),(902,380)],'execute','verify')
arrow('verifyAccept',[(1118,350),(1170,350),(1170,342),(1222,342)],'verify','accepted')
arrow('verifyReview',[(1118,410),(1170,410),(1170,480),(1222,480)],'verify','review')
arrow('noChecker',[(750,448),(750,497)],'execute','unverified')
arrow('repair',[(1010,448),(1010,600),(490,600),(490,448)],'verify','prepare',color='#a8894e')
arrow('getHealth',[(658,807),(742,807)],'get','health',color='#6e9e89')
arrow('healthEvents',[(1018,807),(1102,807)],'health','events',color='#6e9e89')
scene={'type':'excalidraw','version':2,'source':'https://excalidraw.com','elements':elements,'appState':{'gridSize':None,'viewBackgroundColor':'#fafbfd'},'files':{}}
(OUT/'agent-workflow.excalidraw').write_text(json.dumps(scene,indent=2)+'\n')
header='''<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="1140" viewBox="0 0 1600 1140" role="img" aria-labelledby="title desc"><title id="title">Always-on agent workflow</title><desc id="desc">Durable queue routes coding and commands through provider admission, pinned environment setup, execute and verify. Isolated coding replays the saved patch with regression checks and a change policy, then exports review evidence. HTTP monitoring has a dedicated lane. Checkpoints resume verification without repeating completed execution.</desc><defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8394aa"/></marker></defs><rect width="1600" height="1140" rx="28" fill="#fafbfd"/><g font-family="Arial,Helvetica,sans-serif">'''
(OUT/'agent-workflow.svg').write_text(header+'\n'+'\n'.join(svg)+'\n</g></svg>\n')
assert len({item['id'] for item in elements})==len(elements)
for item in elements:
    for key in ('startBinding','endBinding'):
        if item.get(key):assert item[key]['elementId'] in shapes
print('Generated workflow SVG and editable scene:',len(elements),'elements')


# Optional local QA raster export; neither Pillow nor Quick Look is a runtime dependency.
if __name__ == '__main__':
    import sys
    if '--png' in sys.argv:
        import subprocess
        import tempfile
        from PIL import Image
        with tempfile.TemporaryDirectory(prefix='agent-diagram-') as directory:
            preview=Path(directory)/'preview.svg'
            source=(OUT/'agent-workflow.svg').read_text().replace('height="1140" viewBox="0 0 1600 1140"','height="1600" viewBox="0 0 1600 1600"',1)
            preview.write_text(source)
            subprocess.run(['qlmanage','-t','-s','1600','-o',directory,str(preview)],check=True,capture_output=True)
            Image.open(str(preview)+'.png').crop((0,0,1600,1140)).save(OUT/'agent-workflow.png')
