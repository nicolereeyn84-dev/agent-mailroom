/* 塔台调试盘（fable，2026-12-05）。
   只有用 tower-v24-debug.bat 启动（参数 --debug）时，后端才会把这个文件塞进页面。
   作用：用假数据顶替 state / team / letter 三个读接口，并把「已处理」「发信」「待办」改成只改假数据，
   这样可以随手调出各种成员状态、任务表、成员数、项目数来看界面。
   调试启动时后端强制只读，真信箱一个字都不会写；切到「真实」看到的也是只读的真数据。 */
(function(){
"use strict";
const NAMES=['antigravity','codex','fable','gemini','haiku','iris','juno','kite','lumen','mica','nova','onyx','pico','quill','rune','sol','tern','umbra','vega','wren','xeno','yarrow','zephyr','basil','dune','ember','flint','grove','helix','indigo','jade','koi','lark','moss','nettle','opal','pine','quartz','reed','sage'];
const STS=['working','standby','idle','paused','stuck','waiting'];
const WORD={working:'在干活',standby:'待命 · 查信开着',idle:'空闲',paused:'暂停',stuck:'卡住',waiting:'在等你'};
const SHORT={working:'在干活',standby:'待命',idle:'空闲',paused:'暂停',stuck:'卡住',waiting:'在等你'};
const COL={working:'#6dd6a6',standby:'#7dbbee',idle:'#d2c5a4',paused:'#a096cc',stuck:'#f47d6e',waiting:'#f5a95c'};
const FOCUS=['重做主板：成员卡、点阵、额度条','核对数据口径第三节','整理本轮验收清单','改发布脚本的回滚步骤','写周报第二节','补测试信箱的用例','画路线页的草图','清理旧附件'];
const POOL={
  blocking:['成员卡圆角用 18 还是 12？定了我才能出下一版','新版要不要今天放给全部用户','发布脚本要不要带 --force 覆盖旧包','这批素材的授权范围请你确认','数据口径二选一：按自然周还是按滚动 7 天'],
  timed:['周报 18:00 前要你过目','演示稿今晚截稿，看一眼封面','域名今天到期，续不续','评审会前把议程定下来'],
  normal:[['信件小入口一次展示几封','先按 5 封'],['旧截图要不要归档','先归档'],['附录放正文还是另起一份','先另起一份'],['测试箱保留几天','先留 7 天']],
  low:['错别字清单有空看看','图标想换个颜色','README 顺手补一句','把测试箱清一下','旧分支可以删了吗']};
const SUBJ=['进度：主板第二版','请定：放量范围','交付：验收清单','已阅：口径说明','周报草稿','问题：共享盘偶发读失败','交付：截图一组','备忘：下轮目标'];
const TODO=['回 antigravity 的口径问题','周日前看完第二版','把主机上的旧塔台退掉','给设计规范补两张图','想想路线页要什么'];
const PROJ=['官网改版','周报流水线','设计规范','备份演练','文档站','数据清洗','发布值守','实验田','归档整理','知识库','素材库'];
const ALIAS={antigravity:'反重力',fable:'小织',codex:'考官',iris:'鸢尾',nova:'新星'};
const hash=(s,k)=>{let h=2166136261^k;for(let i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,16777619);}h^=h>>>13;h=Math.imul(h,0x5bd1e995);return ((h^(h>>>15))>>>0)/4294967296;};
const fmt=d=>String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')+' '+String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0');
const D={on:true,np:1,P:{label:'调试项目',ms:[],tasks:[],todos:[],letters:[]},others:{},gtodos:[],quota:'mix',seq:1,fold:false,route:'big',rtBlock:false,rtLinks:true,rtSubs:true,rtDelta:false,seen:null};

/* ---------- 假数据 ---------- */
const hasB=(P,w)=>P.tasks.some(t=>t.tier==='blocking'&&t.from===w);
const dst=(P,m)=>m.st==='paused'||m.st==='stuck'?m.st:hasB(P,m.who)?'waiting':m.st;
const unreadOf=(P,m)=>{const s=dst(P,m),r=hash(m.who,3);return s==='paused'?Math.round(r*40):s==='stuck'?3+Math.round(r*6):0;};
function mkLetters(P){
  const out=[],now=Date.now(),n=P.ms.length?Math.min(60,10+P.ms.length*4):0,hub=P.ms[0]&&P.ms[0].who;
  for(let k=0;k<n;k++){
    const who=k%9===4?'owner':P.ms[(k*7+3)%P.ms.length].who;
    const to=who==='owner'||who===hub?(who==='owner'?hub:'owner'):(k%3===0?'owner':hub+(k%4===0?'、owner':''));
    out.push({id:who+'-'+String(n-k).padStart(3,'0'),t:fmt(new Date(now-k*47*60000-hash(who,k)*20*60000)),from:who,to,sub:SUBJ[(k*3+1)%SUBJ.length]+' '+(n-k),
      arts:k%4===1?['截图-0'+(k%5+1)+'.png','说明.md'].slice(0,1+k%2):[],need:false,gate:'',to_me:to.includes('owner'),mine:who==='owner'});
  }
  P.letters=out;
}
function mkTask(P,tier,from){
  const k=D.seq++,i=P.tasks.filter(t=>t.tier===tier).length;
  if(!from){const c=P.ms.filter(m=>m.st!=='paused');from=(c[i%Math.max(1,c.length)]||P.ms[0]).who;}
  const x=POOL[tier][i%POOL[tier].length];
  const t={id:'wait:'+from+':dbg'+k,kind:'wait',key:'dbg'+k,from,tier,need:Array.isArray(x)?x[0]:x,default:Array.isArray(x)?x[1]:'',due:'',source:'',gate:'',age_min:3+i*17};
  if(tier==='timed')t.due=new Date(Date.now()+(i*95-25)*60000).toISOString();   // 第一件故意超时
  if(tier==='blocking'&&i===2)t.gate=from;                                       // 第三件做成「要当面处理」
  P.tasks.push(t);
}
function setN(n){
  const P=D.P,base=['working','standby','idle','paused','idle','working','idle','standby'];
  n=Math.max(1,Math.min(NAMES.length,n));
  while(P.ms.length<n){const i=P.ms.length;P.ms.push({who:NAMES[i],st:base[i%base.length]});}
  P.ms.length=n;P.tasks=P.tasks.filter(t=>P.ms.some(m=>m.who===t.from));mkLetters(P);
}
function setTier(tier,n){
  const P=D.P;n=Math.max(0,Math.min(40,n));let cur=P.tasks.filter(t=>t.tier===tier);
  while(cur.length>n){P.tasks.splice(P.tasks.indexOf(cur.pop()),1);}
  while(cur.length<n){mkTask(P,tier);cur=P.tasks.filter(t=>t.tier===tier);}
}
function setSt(m,st){const P=D.P;P.tasks=P.tasks.filter(t=>!(t.tier==='blocking'&&t.from===m.who));if(st==='waiting'){m.st='working';mkTask(P,'blocking',m.who);}else m.st=st;}
function setTodos(n){n=Math.max(0,Math.min(12,n));const L=D.P.todos;while(L.length>n)L.pop();while(L.length<n){const i=L.length;L.push({id:'d'+D.seq++,text:TODO[i%TODO.length],done:false});}}
function reset(n){D.P.ms=[];D.P.tasks=[];D.P.todos=[];D.gtodos=[];setN(n);}
function other(i){   // 第 i 个旁的项目：样子固定，只为看「项目多了」时顶栏和切换面板
  if(D.others[i])return D.others[i];
  const kind=['need','run','dormant','stuck','run','dormant','run','need','dormant','run','dormant'][(i-1)%11],n=2+((i*3)%5),ms=[];
  for(let k=0;k<n;k++)ms.push({who:NAMES[(i*5+k*3)%NAMES.length],st:kind==='dormant'?(k%2?'paused':'idle'):kind==='stuck'&&k===0?'stuck':['working','standby','idle'][k%3]});
  const P={label:PROJ[(i-1)%PROJ.length]+(i>PROJ.length?' '+(Math.floor((i-1)/PROJ.length)+1):''),ms,tasks:[],todos:[],letters:[]};
  if(kind==='need'){mkTask(P,'blocking',ms[0].who);if(i%2)mkTask(P,'blocking',ms[1].who);}
  mkLetters(P);return D.others[i]=P;
}
const proj=i=>i>0?other(i):D.P;
function quota(m,i){
  const r=hash(m.who,7);if(D.quota==='none'||(D.quota==='mix'&&r<.18))return null;
  const pct=D.quota==='full'?96:D.quota==='low'?Math.round(4+r*14):Math.round(6+hash(m.who,9)*92);
  return {label:(i%2?'周余 ':'5h余 ')+pct+'%',pct,resets:'',note:'',by:m.who,stale:D.quota==='stale'||(D.quota==='mix'&&hash(m.who,11)<.25)};
}
function memVM(P,m,i){
  const st=dst(P,m),r=hash(m.who,3),bt=P.tasks.find(t=>t.tier==='blocking'&&t.from===m.who),focus=st==='standby'?'等下一件事':FOCUS[i%FOCUS.length],unread=unreadOf(P,m);
  const age=st==='working'||st==='waiting'?(r<.5?'刚刚':Math.round(1+r*9)+' 分钟前'):st==='standby'?Math.round(2+r*15)+' 分钟前':Math.round(1+r*11)+' 小时前';
  const doing=st==='paused'?(unread?'休眠期收到 '+unread+' 封，唤醒后再读':focus):st==='stuck'?unread+' 封没读，最早一封 '+Math.round(1+r*8)+' 小时前':st==='waiting'?bt.need.slice(0,26):focus;
  return {who:m.who,quota:quota(m,i),word:WORD[st],kind:st,doing,state:st,age,focus,stale:false,warn:'',st,paused_unread:st==='paused'?unread:0};
}
function projVM(P){
  const mv=P.ms.map((m,i)=>memVM(P,m,i)),order=['blocking','timed','normal','low'],cd=P.cards||{m:{},order:[]},nicks={};
  mv.forEach(m=>{const x=cd.m[m.who]||{};Object.assign(m,{nick:x.nick||'',tag:x.tag||'',skin:x.skin||'plain',glyph:x.glyph||'',narrow:!!x.narrow});if(x.nick)nicks[m.who]=x.nick;});
  if(cd.order.length){const pos={};cd.order.forEach((w,i)=>pos[w]=i);mv.sort((a,b)=>(pos[a.who]==null?999:pos[a.who])-(pos[b.who]==null?999:pos[b.who]));}
  const tasks=P.tasks.map(t=>Object.assign({},t,{waited:t.age_min<60?'等了 '+t.age_min+' 分钟':'等了 '+Math.round(t.age_min/60)+' 小时'})).sort((a,b)=>order.indexOf(a.tier)-order.indexOf(b.tier));
  const nb=tasks.filter(t=>t.tier==='blocking').length,sts=mv.map(m=>m.st),stuck=P.ms.find(m=>dst(P,m)==='stuck');
  const lvl=nb?'need':stuck?'stuck':sts.some(s=>s==='working'||s==='standby')?'run':'dormant',working=sts.filter(s=>s==='working').length;
  return {label:P.label,level:lvl==='dormant'?'quiet':lvl,level24:lvl,fig:lvl==='need'?'等你':lvl==='stuck'?stuck.who+' 积压 '+unreadOf(P,stuck)+' 封':'',act:working+'/'+mv.length,count:nb,queue:[],
    members:mv,timeline:P.letters.slice(0,20),pin:P.letters.length>5?{id:P.letters[5].id,subject:P.letters[5].sub}:null,hint:'',status:'',total:P.letters.length,
    hub:P.ms[0]?P.ms[0].who:'',peers:P.ms.map(m=>m.who),human_known:true,error:'',tasks,working,todos:P.todos,
    aliases:Object.assign(Object.fromEntries(P.ms.filter(m=>ALIAS[m.who]).map(m=>[m.who,ALIAS[m.who]])),nicks),imp_seen:(P.imp||[]).slice()};
}
function vm(){const ps=[projVM(D.P)];for(let i=1;i<D.np;i++)ps.push(projVM(other(i)));
  return {human:'owner',read_only:false,now:new Date().toTimeString().slice(0,8),tz:'',projects:ps,todos_global:D.gtodos,debug:true,sound:Object.assign({mute:false,level:'soft',tone:'rise',on:{blocking:true,gate:true,timed:false,important:false,stuck:false},quiet:{from:'',to:''},file:false},D.sound||{}),me:{name:D.me||''}};}
function teamVM(P){
  const members={};
  P.ms.forEach(m=>{
    const st=dst(P,m),r=hash(m.who,5),act=[];
    for(let c=0;c<24;c++){const x=hash(m.who,20+c);let v=x<.62?0:Math.round((x-.6)*14);
      if(st==='paused'&&c>10)v=0;if(st==='idle'&&c>19)v=0;if((st==='working'||st==='waiting')&&c>=21)v=Math.max(v,1+Math.round(x*5));act.push(v);}
    const mine=P.letters.filter(l=>l.from===m.who),sent=act.reduce((a,b)=>a+b,0)+Math.round(r*30);
    members[m.who]={score:{sent,received:Math.round(sent*.8+r*10),unread:unreadOf(P,m),files:Math.round(hash(m.who,6)*26),read_lag:Math.round(2+r*50)+'m前',asked_you:Math.round(hash(m.who,8)*6),short_pct:90},
      waits:P.tasks.filter(t=>t.from===m.who).map(t=>({on:'owner',need:t.need,age:t.age_min+'m前',you:true})),
      deliverables:mine.filter(l=>l.arts.length).slice(0,8).map(l=>({kind:'letter',id:l.id,t:l.t,from:l.from,to:l.to,sub:l.sub,gate:'',names:l.arts,more:0})),act};
  });
  return {ok:true,members,letters:P.letters,total:P.letters.length,route:routeVM(P)};
}
/* 路线假数据三套（调试盘「路线」那一行切换）：
   big    大项目的路线样本：7 条并行线、40 个里程碑、8 条成果。内容是虚构的（一个通用的应用项目），
          形状照着一个真实大项目的路线：每条线几步、做到哪、负责人的各种写法、哪几步有到点时间。
          时间按「样本写下的那一刻 = 现在」整体平移，否则过几天全是过期红字，看不出平时的样子。
   small  单线 5 个里程碑，不分线，成果带附件。
   none   中枢还没写路线。
   「卡住一件」把第一件进行中的改成卡住（样本里没有卡住的）。 */
const BIG=/*SAMPLE*/{"roadmap":{"summary":"1.0 线上观察（第 2 天）与第一批功能发布前收尾并行；第二批和三处小修的方案在中枢攒着，等第一批发完再送审。","updated":"2026-12-06T06:00:00+00:00","updated_by":"s","tracks":[{"key":"a","title":"A 线上观察线","note":"1.0 已上线，每天看数，观察期到本周日满"},{"key":"b","title":"B 第一批「提醒与清单」","note":"清单、计时、转提醒、纪念日四件，加每天的数和文案第二版"},{"key":"c","title":"C 三处小修线","note":"修 1.0 里三个小毛病，排在第一批发完后、第二批前"},{"key":"d","title":"D 第二批「搜索与标签」","note":"搜索、标签、图标两张、草稿箱、小组件甲乙、定时提醒"},{"key":"e","title":"E 第三批导出线","note":"导出成文档和打印，分享另排"},{"key":"f","title":"F 对外开放线","note":"先请一位试用，再放开报名"},{"key":"g","title":"G 路线图和说明页线","note":"路线图第 4 稿要总设计定；各批「要你做的事」那一页"}],"milestones":[{"key":"a1","track":"a","title":"1.0 上线启动","status":"done","owner":"集成（当面口令）","due":"2026-12-05T07:00:00+00:00","note":"留了回退点"},{"key":"a2","track":"a","title":"观察第 1 天的数","status":"done","owner":"c","due":null,"note":"没有异常，花费在预算内"},{"key":"a3","track":"a","title":"掉线恢复","status":"done","owner":"c","due":"2026-12-06T02:00:00+00:00","note":"下午服务器重启后没有自启"},{"key":"a4","track":"a","title":"观察第 2 天的数","status":"todo","owner":"集成手核六项","due":"2026-12-06T13:30:00+00:00","note":"下午到晚上那段多半缺"},{"key":"a5","track":"a","title":"观察期满","status":"todo","owner":null,"due":"2026-12-07T13:30:00+00:00","note":"不挡第一批发布（已定）"},{"key":"b1","track":"b","title":"计时卡顿修完封存","status":"done","owner":"c","due":null,"note":"多等的时间从 11 秒降到 1 秒"},{"key":"b2","track":"b","title":"修复版换机复跑","status":"done","owner":"f","due":null,"note":"同样过"},{"key":"b3","track":"b","title":"修订候选版封存","status":"done","owner":"c","due":null,"note":"总设计选甲；全套测试通过"},{"key":"b4","track":"b","title":"新版四段真实回放","status":"done","owner":"集成（她授权）","due":null,"note":"四条硬线都是 0"},{"key":"b5","track":"b","title":"候选版换机复跑","status":"active","owner":"f","due":null,"note":"已派，优先做"},{"key":"b6","track":"b","title":"清单三处日期读法只读核","status":"active","owner":"c","due":null,"note":"凌晨说「明天」、「3 点」算成凌晨、夏令时；低优先"},{"key":"b7","track":"b","title":"第十包（发布前一眼）送总设计","status":"todo","owner":"中枢→总设计","due":null,"note":"等复跑结果和引用数"},{"key":"b8","track":"b","title":"过目页、联调点头","status":"todo","owner":"owner","due":null,"note":"那一页第 4 稿"},{"key":"b9","track":"b","title":"当面说「发布」，发完试一次计时","status":"todo","owner":"owner","due":null,"note":"中枢放行后"},{"key":"c1","track":"c","title":"查清三个毛病","status":"done","owner":"集成只读","due":null,"note":"视频不显示、看图没接上、追问太多"},{"key":"c2","track":"c","title":"总设计定四处改法","status":"done","owner":"o","due":null,"note":"第二处是读完反馈原话定的"},{"key":"c3","track":"c","title":"反馈遮掉一处后交总设计、读完删","status":"done","owner":"c","due":null,"note":"中枢没读原话"},{"key":"c4","track":"c","title":"小修方案第 2 稿","status":"done","owner":"s","due":null,"note":"草稿；附一 3 条等总设计"},{"key":"c5","track":"c","title":"试跑用的样例数据第 1 稿","status":"done","owner":"s","due":null,"note":"9 段，花费有上限"},{"key":"c6","track":"c","title":"两件选择题","status":"todo","owner":"owner","due":null,"note":"撞到上限停不停；中枢能不能读回复"},{"key":"c7","track":"c","title":"总设计看全文→交集成→发布","status":"todo","owner":"总设计→集成","due":null,"note":"第一批发完后"},{"key":"d1","track":"d","title":"八份方案","status":"active","owner":"s","due":null,"note":"搜索第七版、定时提醒第 2 稿是今晚新出的"},{"key":"d2","track":"d","title":"送审前核对（包、定时提醒）","status":"done","owner":"f","due":null,"note":"都已并进新稿"},{"key":"d3","track":"d","title":"给总设计的包第 2 稿","status":"done","owner":"s","due":null,"note":"18 条，待送"},{"key":"d4","track":"d","title":"包送总设计、定","status":"todo","owner":"o","due":null,"note":"第一批发完后送"},{"key":"d5","track":"d","title":"那一页三件","status":"todo","owner":"owner","due":null,"note":"搜索不盲测、查询句式、文案第 93 行"},{"key":"d6","track":"d","title":"集成开工、试跑、发布","status":"todo","owner":"c","due":null,"note":"试跑合成一次"},{"key":"e1","track":"e","title":"导出第 5 稿、分享第 4 稿","status":"done","owner":"s","due":null,"note":"草稿；分享挪出第三批"},{"key":"e2","track":"e","title":"版式挑定","status":"active","owner":"她（另开的会话）","due":null,"note":"信箱这边不跟"},{"key":"e3","track":"e","title":"版式要定包（18 条）","status":"todo","owner":"中枢→总设计","due":null,"note":"第三批前送"},{"key":"e4","track":"e","title":"本机试导出","status":"todo","owner":"她当面","due":"下周日以后","note":"观察期满以后（已定）"},{"key":"f1","track":"f","title":"报名页前半（拆成两段）","status":"done","owner":"c","due":null,"note":"在第一批里"},{"key":"f2","track":"f","title":"对外开放开工单第 3 稿","status":"active","owner":"s","due":null,"note":"件 0 到件 9"},{"key":"f3","track":"f","title":"计费改两处","status":"todo","owner":"c","due":"放开报名以前","note":"硬条件"},{"key":"f4","track":"f","title":"多人盲测试跑","status":"todo","owner":"c","due":null,"note":"花费有上限"},{"key":"f5","track":"f","title":"先请一位试用，再放开报名","status":"todo","owner":"她在场","due":null,"note":"不按天、不绑日期"},{"key":"g1","track":"g","title":"路线图第 4 稿草稿 2＋对外开放要定包","status":"todo","owner":"o","due":null,"note":"9＋7 条，跟第二批的包一起送"},{"key":"g2","track":"g","title":"第一批那一页第 4 稿","status":"done","owner":"s","due":null,"note":"等放行"},{"key":"g3","track":"g","title":"第二批那一页第 1 稿","status":"active","owner":"s","due":null,"note":"今晚加了定时提醒"},{"key":"g4","track":"g","title":"六个新页面请她看一眼","status":"todo","owner":"owner","due":null,"note":"台账里还没见回音"}]},"outcomes":[{"kind":"letter_done","by":"c","at":"2026-12-06T05:30:00+00:00","text":"新版四段真实回放全过，四条硬线都是 0，登记对不上的那一处已修好"},{"kind":"letter_done","by":"c","at":"2026-12-06T05:30:00+00:00","text":"修订候选版封存，全套测试通过，两项耗时指标没有上涨"},{"kind":"letter_done","by":"o","at":"2026-12-06T05:00:00+00:00","text":"读完反馈原话，定稿第二处改法四行字（接话、不追问、不乱猜、回多少跟着对方）"},{"kind":"letter_done","by":"c","at":"2026-12-06T02:00:00+00:00","text":"1.0 掉线后重新上线恢复"},{"kind":"letter_done","by":"f","at":"2026-12-06T01:30:00+00:00","text":"修复版换机复跑通过（计时 1.1 秒）"},{"kind":"letter_done","by":"c","at":"2026-12-06T01:00:00+00:00","text":"计时卡顿修完封存，多等的时间从 11 秒降到 1 秒，全套测试通过"},{"kind":"letter_done","by":"c","at":"2026-12-05T13:30:00+00:00","text":"1.0 线上观察第 1 天跑完，没有异常，花费在预算内"},{"kind":"letter_done","by":"c","at":"2026-12-05T07:00:00+00:00","text":"1.0 上线启动，留了回退点"}]};/*END*/
/* 跨线的先后（科技树上的连线）。这 5 条跟着样本的备注走，只为看连线长什么样：
   「第一批发完后」→ 等 b9；「观察期满以后」→ 等 a5；「那一页第 4 稿」→ 等 g2；「那一页三件」→ 等 g3。调试盘「跨线连线」可关。 */
const LINKS={c7:['b9'],d4:['b9'],e4:['a5'],b8:['g2'],d5:['g3']};
/* 小线（一条线挂在另一条线下面）。样本里 7 条都是顶层线；这两处是示意，只为看小线和分叉长什么样：
   C 挂在 B 下面、从 b4 分出来；E 挂在 D 下面、从 d3 分出来。调试盘「小线（示意）」可关。 */
const SUBS={c:['b','b4'],e:['d','d3']};
/* 调试盘对样本动三处：时间整体平移到现在；负责人 s / c / f / o 换成调试盘里的头四个成员（不然成员卡上对不上人）；
   「有变化」点亮时改四件（做完两件、开工一件、一件改归用户），用来看「上次看过以后变了什么」。 */
const DELTA={b5:{status:'done'},a4:{status:'done'},b7:{status:'active'},d4:{owner:'owner'}};
function bigRoute(){
  const who={};['s','c','f','o'].forEach((k,i)=>{if(D.P.ms[i])who[k]=D.P.ms[i].who;});
  const R=BIG.roadmap,shift=Date.now()-new Date(R.updated),isISO=s=>/^\d{4}-\d\d-\d\d/.test(s||'')&&!isNaN(new Date(s));
  return {has:true,summary:R.summary,updated:fmt(new Date(Date.now()-9*60000)),by:R.updated_by,tracks:R.tracks.map(t=>{const s=D.rtSubs&&SUBS[t.key];return {key:t.key,title:t.title,note:t.note,parent:s?s[0]:'',from:s?s[1]:''};}),
    milestones:R.milestones.map(x=>Object.assign({},x,D.rtDelta?DELTA[x.key]:null)).map(x=>({key:x.key,track:x.track||'',after:D.rtLinks?(LINKS[x.key]||[]):[],title:x.title,status:x.status,owner:who[x.owner]||x.owner||'',
      due:isISO(x.due)?new Date(+new Date(x.due)+shift).toISOString():'',when:x.due&&!isISO(x.due)?x.due:'',note:x.note||'',updated:''})),
    outcomes:BIG.outcomes.map(o=>({kind:'letter',by:o.by,t:fmt(new Date(+new Date(o.at)+shift)),text:o.text,letter:'',sub:'',key:'',result:'',arts:[]}))};
}
/* 压力档：线多、支线多、里程碑多时路线页撑不撑得住。数据是按固定规律编的（每次一样）：
   有走完的线、没开始的线、一条很长的线、几处卡住、几件归你，后面的线有的要等前面线的某一步。 */
function manyRoute(nT){
  const AB='ABCDEFGHJKLMNPQRSTUVWXYZ',NM=['线上观察','首批收尾','界面小修','搜索','导出','对外开放','说明页','日期读法','定时提醒','图标两张','草稿箱','多人协作','复跑','回退演练','看数','文案','小组件','打印','试装','台账','权限口令','样例数据','盲测','封存'],
    ST=['查清','出稿','过目','复跑','联调','定稿','送审','发布','看数','收尾'],WHO=['c','s','o','f','中枢→总设计','集成'],tracks=[],ms=[];
  for(let i=0;i<nT;i++){
    const k=AB[i%AB.length].toLowerCase()+(i>=AB.length?'2':''),n=i===2?34:4+(i*7)%9,fin=i%6===5,cold=i%7===3,nd=fin?n:cold?0:Math.max(1,Math.round(n*((i*37)%80+10)/100)),na=fin||cold?0:1+i%2;
    const sub=D.rtSubs&&i%4===3,top=sub?tracks.filter(t=>!t.parent).pop():null;   // 每四条里有一条是小线，挂在前面最近的顶层线下面，从它的第二步分出来
    tracks.push({key:k,title:k.toUpperCase()+' '+NM[i%NM.length]+'线',note:'压力档编出来的第 '+(i+1)+' 条线',parent:top?top.key:'',from:top?top.key+'2':''});
    for(let j=0;j<n;j++){
      const st=j<nd?'done':j<nd+na?(i%9===4&&j===nd?'blocked':'active'):'todo',mine=st==='todo'&&(i*3+j)%11===0;
      ms.push({key:k+(j+1),track:k,after:D.rtLinks&&i>1&&i%4===2&&j===nd+na?[tracks[i-2].key+'2']:D.rtLinks&&i%5===1&&i&&j===Math.min(n-1,nd+na+1)?[tracks[i-1].key+'1']:[],
        title:NM[i%NM.length]+ST[j%ST.length]+(j>=ST.length?' 第 '+(Math.floor(j/ST.length)+1)+' 轮':''),status:st,owner:mine?'owner':WHO[(i+j)%WHO.length],
        due:st!=='done'&&(i+j)%6===0?new Date(Date.now()+((i+j)%5-1)*7200000).toISOString():'',when:'',note:st==='blocked'?'等上一条线的结果，卡了半天':'',updated:''});
    }
  }
  return {has:true,summary:'压力档：'+nT+' 条线 '+ms.length+' 个里程碑，看线一多、支线一多时这一页怎么收。',updated:fmt(new Date(Date.now()-9*60000)),by:'s',tracks,milestones:ms,outcomes:[]};
}
function routeVM(P){
  const kind=P===D.P?D.route:'small';
  if(!P.ms.length||kind==='none')return {has:false,summary:'',updated:'',by:'',tracks:[],milestones:[],outcomes:[]};
  const r=kind==='big'?bigRoute():kind==='many12'?manyRoute(12):kind==='many24'?manyRoute(24):smallRoute(P);
  if(D.rtBlock&&P===D.P){const b=r.milestones.find(x=>x.status==='active');if(b)b.status='blocked';}
  return r;
}
function smallRoute(P){   // 两个做完、一个进行中（带到点时间）、两个没开始
  const w=k=>P.ms[k%P.ms.length].who,iso=h=>new Date(Date.now()+h*3600000).toISOString(),withArts=P.letters.filter(l=>l.arts.length&&!l.mine);
  const TXT=['主板第三版：成员多、项目多两种摆法','调试盘：六种状态和任务表都能一键调出来','程序层三处修掉：误关、托盘、黑窗口','接线体检：三种读法对账一致','协议四项落盘位置定稿','回归 84 项全绿'];
  return {has:true,summary:'外观已定调，正在把塔台合进 v2.4 候选目录',updated:fmt(new Date(Date.now()-50*60000)),by:w(0),tracks:[],
    milestones:[{key:'m1',track:'',title:'主板外观定调',status:'done',owner:w(2),due:'',when:'',note:'用户主机实跑后确认',updated:''},
      {key:'m2',track:'',title:'内核新协议：分层、到点、成果、路线、昵称',status:'done',owner:w(0),due:'',when:'',note:'',updated:''},
      {key:'m3',track:'',title:'塔台合入候选目录并补齐四项',status:'active',owner:w(2),due:iso(5),when:'',note:'路线与成果页、昵称、附件打开、全员普通消息',updated:''},
      {key:'m4',track:'',title:'宿主机全量独立验收',status:'todo',owner:w(1),due:iso(30),when:'',note:'',updated:''},
      {key:'m5',track:'',title:'v2.4 封版',status:'todo',owner:'owner',due:'',when:'验收过了以后',note:'',updated:''}],
    outcomes:TXT.map((text,k)=>{const l=withArts[k%Math.max(1,withArts.length)];
      return k===4?{kind:'pool',by:w(0),t:fmt(new Date(Date.now()-k*3*3600000)),text,letter:'',sub:'',key:'protocol',result:'见协议契约',arts:[]}:
        {kind:'letter',by:l?l.from:w(k),t:l?l.t:fmt(new Date()),text,letter:l?l.id:'',sub:l?l.sub:'',key:'',result:'',arts:l?l.arts:[]};})};
}

/* ---------- 顶替页面的接口 ---------- */
window.towerMock=function(name,body){
  if(!D.on)return undefined;
  const path=name.split('?')[0],q=new URLSearchParams(name.split('?')[1]||''),P=proj(Math.min(D.np-1,body?+body.p||0:+(q.get('p')||0)));
  if(path==='state')return vm();
  if(path==='team')return teamVM(P);
  if(path==='letter'){const l=P.letters.find(x=>x.id===q.get('id'));
    return {ok:true,text:'【调试盘的假信，不在真信箱里】\n\n'+(l?l.sub:q.get('id'))+'\n\n这里是正文。电报体，四百五十字以内。\n1. 第一条。\n2. 第二条。\n3. 第三条。'};}
  if(path==='resolve'){P.tasks=P.tasks.filter(t=>!(t.key===body.key&&t.from===body.from));panel();return {ok:true,msg:'模拟：已处理（没有动真信箱）'};}
  if(path==='send'){
    const hub=P.ms[0].who,to=body.to==='all'?P.ms.map(m=>m.who).join('、'):body.to==='one'?body.who+(body.cc_hub&&body.who!==hub?'、'+hub:''):hub;
    P.letters.unshift({id:'owner-'+(900+D.seq++),t:fmt(new Date()),from:'owner',to,sub:(body.to==='one'?'用户留言：':body.to==='all'&&body.urgent===false?'用户给全员的消息：':'突发指令：')+String(body.text).slice(0,30),arts:[],need:false,gate:'',to_me:false,mine:true});
    return {ok:true,msg:'模拟：已发给 '+to+'（没有真的发信）'};}
  if(path==='seen'){if(body.op==='set'){D.seen={at:fmt(new Date()),ms:body.ms};return {ok:true};}return {ok:true,at:D.seen?D.seen.at:'',ms:D.seen?D.seen.ms:null};}
  if(path==='open')return {ok:true,msg:'模拟：打开 '+body.name+'（调试盘里没有真文件）'};
  if(path==='todo'){
    const L=body.scope==='global'?D.gtodos:P.todos;
    if(body.op==='add')L.push({id:'d'+D.seq++,text:String(body.text).slice(0,200),done:false});
    else if(body.op==='toggle'){const x=L.find(x=>x.id===body.id);if(x)x.done=!x.done;}
    else if(body.op==='clear'){const keep=L.filter(x=>!x.done);L.length=0;keep.forEach(x=>L.push(x));}
    panel();return {ok:true};}
  if(path==='probe'){
    const WHY={working:'最近一次动作在 3 分钟前，登记的是 main',standby:'最近一次动作在 6 分钟前，登记的是待命',idle:'最近一次动作是 5 小时前，超过 20 分钟就算空闲',
      paused:'打了暂停标记，之后没有新动作',stuck:'好几封信没读，最早一封超过 10 分钟（满 3 封就算卡住）',waiting:'有一件卡线的事在等你拍板'};
    const sg=(k,src,v,age,lv)=>({k,src,v,age,lv});
    return {ok:true,label:P.label,root:'',at:new Date().toTimeString().slice(0,8),read_only:true,
      checks:[{name:'调试盘',ok:true,detail:'现在看的是假数据，没有读信箱。切到「真实（只读）」再点开，才是对真信箱的体检'}],
      members:P.ms.map((m,i)=>{const st=dst(P,m),mv=memVM(P,m,i),fresh=st==='working'||st==='waiting'||st==='standby',q=mv.quota,u=unreadOf(P,m);
        return {who:m.who,st,word:SHORT[st],why:WHY[st],unread:u,quota:q?q.label+'（'+q.by+' 报的）':'',
          signals:[sg('查信心跳','heartbeat.json',fresh?'今天':'没有：TA 没开着轮询查信',fresh?mv.age:'',fresh?'ok':'none'),
            sg('最近发信','sent/',m.who+'-0'+(10+i),fresh?mv.age:'5 小时前',fresh?'ok':'old'),
            sg('最近读信','receipts/',st==='stuck'?'昨天':'今天',st==='stuck'?'1 天前':fresh?mv.age:'5 小时前',fresh?'ok':'old'),
            sg('登记焦点','focus.json',(st==='standby'?'idle':'main')+' · '+mv.focus,fresh?mv.age:'5 小时前',fresh?'ok':'old')],
          tally:{scan:[20+i,u],kernel:[20+i,u],raw:[20+i,u],ok:true}};}),
      gaps:P.ms.filter((m,i)=>!quota(m,i)).map(m=>m.who+' 没报额度（没有 quota.json），额度条是空的')};}
  // v2.5 新接口：调试盘里只在页面上演示，什么都不存
  if(path==='answer'){P.tasks=P.tasks.filter(t=>!(t.key===body.key&&t.from===body.from));panel();return {ok:true,posted:true,msg:'模拟：已发出并消掉（没有动真信箱）'};}
  if(path==='card'){const cd=P.cards||(P.cards={m:{},order:[]});
    if(body.op==='order'){cd.order=(body.order||[]).slice();return {ok:true};}
    if(body.op==='reset'){delete cd.m[body.who];return {ok:true};}
    if(body.op==='set'){const x=cd.m[body.who]||(cd.m[body.who]={});['nick','tag','skin','glyph','narrow'].forEach(k=>{if(k in body)x[k]=body[k];});return {ok:true};}
    return {ok:false,msg:'调试盘不演示手记额度，要在真信箱上试'};}
  if(path==='imp'){(P.imp||(P.imp=[])).push(body.id);return {ok:true,seen:P.imp.slice()};}
  if(path==='proj')return {ok:false,msg:'调试盘不演示移出 / 接入 / 人工接力，要在真信箱上试'};
  // v2.6 新接口
  if(path==='sound'){const sd=D.sound||(D.sound={on:{blocking:true,gate:true,timed:false,important:false,stuck:false}});
    if(body.op==='mute'){sd.mute=!!body.on;return {ok:true,mute:sd.mute,msg:'模拟：提示音'+(sd.mute?'已静音':'已打开')+'（调试盘不出声）'};}
    if(body.op==='set'){['tone','level','quiet'].forEach(k=>{if(k in body)sd[k]=body[k];});if(body.on)Object.assign(sd.on,body.on);return {ok:true,msg:'模拟：记下了（调试盘不出声）'};}
    return {ok:true,msg:body.op==='test'?'':'调试盘不打开文件夹'};}
  if(path==='me'){D.me=String(body.name||'').trim().slice(0,16);return {ok:true,name:D.me,msg:'模拟：以后叫你「'+(D.me||'用户')+'」（没有写进真信箱）'};}
  if(path==='pause'){const m=P.ms.find(x=>x.who===body.who);if(!m)return {ok:false,msg:'信箱里没有这个成员'};
    P.tasks=P.tasks.filter(t=>!(t.tier==='blocking'&&t.from===m.who));m.st='paused';panel();return {ok:true,msg:'模拟：已让 '+m.who+' 休眠（没有动真信箱）'};}
  return {ok:false,msg:'调试盘没有模拟这个接口'};
};

/* ---------- 一键场景 ---------- */
const PRE={
  calm(){reset(4);},
  one(){reset(4);mkTask(D.P,'blocking');},
  three(){reset(5);mkTask(D.P,'blocking');mkTask(D.P,'blocking');mkTask(D.P,'blocking');},
  stuck(){reset(4);D.P.ms[1].st='stuck';},
  six(){reset(6);['working','standby','idle','paused','stuck','working'].forEach((s,i)=>D.P.ms[i].st=s);mkTask(D.P,'blocking',D.P.ms[5].who);},
  full(){const P=D.P;P.tasks=[];setTier('blocking',2);setTier('timed',3);setTier('normal',3);setTier('low',4);P.todos=[];setTodos(3);P.todos[1].done=true;
    D.gtodos=[{id:'g1',text:'每周日清一次全局待办',done:false},{id:'g2',text:'换显示器支架',done:true}];},
  empty(){D.P.tasks=[];D.P.todos=[];D.gtodos=[];}
};
reset(4);

/* ---------- 面板 ---------- */
let box=null;
const CSS='.dbg{position:fixed;right:18px;top:84px;width:324px;z-index:50;border-radius:14px;background:rgba(18,23,30,.96);color:#e8edf2;font:12px/1.5 "Microsoft YaHei UI","Microsoft YaHei",sans-serif;box-shadow:0 16px 50px rgba(0,0,0,.55),0 0 0 1px rgba(255,255,255,.14);user-select:none}'+
  '.dbg.fold{width:auto;top:20px!important;right:584px!important;left:auto!important}.dbg.fold .dbg-b{display:none}'+   /* 收起时停在顶栏中间的空当，不挡东西 */
  
  '.dbg-h{height:36px;display:flex;align-items:center;gap:8px;padding:0 6px 0 14px;cursor:move;font-weight:700;letter-spacing:.1em;white-space:nowrap}'+
  '.dbg-h small{font-weight:400;color:#8d99a6;letter-spacing:0}.dbg-h button{margin-left:auto;width:26px;height:24px;border-radius:7px;text-align:center;color:#bac4ce}.dbg-h button:hover{background:rgba(255,255,255,.12)}'+
  '.dbg-b{padding:0 12px 12px;max-height:calc(100vh - 140px);overflow:hidden auto}'+
  '.dbg-r{display:flex;flex-wrap:wrap;align-items:center;gap:5px;margin-top:9px}.dbg-r>em{width:100%;font-style:normal;color:#8d99a6;font-size:11px;letter-spacing:.1em}'+
  '.dbg .b{height:24px;padding:0 9px;border-radius:7px;background:rgba(255,255,255,.09);color:#e8edf2;font-size:12px;white-space:nowrap}.dbg .b:hover{background:rgba(255,255,255,.2)}.dbg .b.on{background:#5b8cff;color:#fff}'+
  '.dbg .b.sq{width:24px;padding:0;text-align:center}.dbg .num{min-width:20px;text-align:center;font:600 14px Bahnschrift,"Segoe UI",sans-serif}.dbg .lab{color:#bac4ce;margin-left:4px}'+
  '.dbg .st{border-left:3px solid var(--c)}'+
  '.dbg-ms{display:flex;flex-wrap:wrap;gap:4px;max-height:104px;overflow:hidden auto;width:100%}.dbg-ms button{height:22px;padding:0 7px;border-radius:6px;font-size:11px;background:rgba(255,255,255,.06);border-left:3px solid var(--c);color:#e8edf2;white-space:nowrap}.dbg-ms button:hover{background:rgba(255,255,255,.16)}'+
  '.dbg-n{margin-top:10px;color:#8d99a6;font-size:11px;line-height:1.6}';
const btn=(d,v,label,on,extra)=>'<button class="b'+(on?' on':'')+(extra||'')+'" data-d="'+d+'" data-v="'+v+'">'+label+'</button>';
const step=(d,label,n)=>'<span class="lab">'+label+'</span>'+btn(d,'-1','−',0,' sq')+'<span class="num">'+n+'</span>'+btn(d,'1','+',0,' sq');
function panel(){
  if(!box)return;
  const P=D.P,cnt=t=>P.tasks.filter(x=>x.tier===t).length;
  box.className='dbg'+(D.fold?' fold':'');
  box.innerHTML='<div class="dbg-h">调试盘<small>'+(D.on?'假数据，不碰真信箱':'真数据，只读')+'</small><button data-d="fold" title="收起 / 展开">'+(D.fold?'＋':'—')+'</button></div><div class="dbg-b">'+
    '<div class="dbg-r"><em>数据</em>'+btn('on','1','模拟',D.on)+btn('on','0','真实（只读）',!D.on)+btn('replay','1','重播入场动效')+'</div>'+
    (D.on?
    '<div class="dbg-r"><em>一键场景</em>'+btn('pre','calm','平静')+btn('pre','one','一件等你')+btn('pre','three','三件等你')+btn('pre','stuck','有人卡住')+btn('pre','six','六种状态')+'</div>'+
    '<div class="dbg-r"><em>规模</em>'+step('n','成员',P.ms.length)+[3,6,12,30].map(n=>btn('nset',n,n+' 人',P.ms.length===n)).join('')+'</div>'+
    '<div class="dbg-r">'+step('np','项目',D.np)+[1,4,8,12].map(n=>btn('npset',n,n+' 个',D.np===n)).join('')+'</div>'+
    '<div class="dbg-r"><em>全部成员设为</em>'+STS.map(s=>'<button class="b st" style="--c:'+COL[s]+'" data-d="all" data-v="'+s+'">'+SHORT[s]+'</button>').join('')+'</div>'+
    '<div class="dbg-r"><em>单个成员（点一下换一种状态）</em><div class="dbg-ms">'+P.ms.map(m=>{const s=dst(P,m);return '<button style="--c:'+COL[s]+'" data-d="m" data-v="'+m.who+'" title="'+SHORT[s]+'">'+m.who+'</button>';}).join('')+'</div></div>'+
    '<div class="dbg-r"><em>任务表</em>'+step('t-blocking','卡线',cnt('blocking'))+step('t-timed','限时',cnt('timed'))+'</div>'+
    '<div class="dbg-r">'+step('t-normal','支线',cnt('normal'))+step('t-low','小事',cnt('low'))+'</div>'+
    '<div class="dbg-r">'+step('todo','我的待办',P.todos.length)+btn('pre','full','全满')+btn('pre','empty','清空')+'</div>'+
    '<div class="dbg-r"><em>额度</em>'+[['mix','有高有低'],['full','全满'],['low','全低'],['stale','全旧'],['none','没数据']].map(x=>btn('quota',x[0],x[1],D.quota===x[0])).join('')+'</div>'+
    '<div class="dbg-r"><em>路线</em>'+[['big','大路线 7 线 40 个'],['small','单线 5 个'],['none','没写路线']].map(x=>btn('route',x[0],x[1],D.route===x[0])).join('')+'</div>'+
    '<div class="dbg-r">'+[['many12','压力：12 线'],['many24','压力：24 线']].map(x=>btn('route',x[0],x[1],D.route===x[0])).join('')+btn('rtblock','1','卡住一件',D.rtBlock)+btn('rtlinks','1','跨线连线（示意）',D.rtLinks)+btn('rtsubs','1','小线（示意）',D.rtSubs)+btn('rtdelta','1','有变化（改四件）',D.rtDelta)+'</div>'+
    '<div class="dbg-n">调的是第一个项目「调试项目」，其余项目是固定样子。在页面上点「已处理」、发信、加待办，改的也只是这里的假数据。</div>'
    :'<div class="dbg-n">现在看到的是真信箱的数据。调试启动时后端强制只读，所以输入框和「已处理」不会出现。</div>')+'</div>';
}
/* rebase：换了一套路线等于换了个项目，「上次看过」要重新记，不然新的一整页都被标成「新加」。 */
function refresh(rebase){if(typeof load==='function')load().then(()=>typeof loadTeam==='function'?loadTeam():0).then(()=>{
  if(rebase&&typeof S==='object'&&S.rt){S.rt.base=null;S.rt.needBase=true;if(typeof render==='function')render();}});}
function act(d,v){
  const P=D.P;
  if(d==='fold'){D.fold=!D.fold;panel();return;}
  if(d==='replay'){if(typeof intro==='function')intro();return;}
  if(d==='on')D.on=v==='1';
  else if(d==='pre')PRE[v]();
  else if(d==='n')setN(P.ms.length+ +v);
  else if(d==='nset')setN(+v);
  else if(d==='np'||d==='npset'){D.np=Math.max(1,Math.min(24,d==='np'?D.np+ +v:+v));}
  else if(d==='all')P.ms.forEach(m=>setSt(m,v));
  else if(d==='m'){const m=P.ms.find(x=>x.who===v);if(m)setSt(m,STS[(STS.indexOf(dst(P,m))+1)%STS.length]);}
  else if(d.startsWith('t-')){const t=d.slice(2);setTier(t,P.tasks.filter(x=>x.tier===t).length+ +v);}
  else if(d==='todo')setTodos(P.todos.length+ +v);
  else if(d==='quota')D.quota=v;
  else if(d==='route'){D.route=v;D.seen=null;}
  else if(d==='rtblock')D.rtBlock=!D.rtBlock;
  else if(d==='rtlinks')D.rtLinks=!D.rtLinks;
  else if(d==='rtsubs')D.rtSubs=!D.rtSubs;
  else if(d==='rtdelta')D.rtDelta=!D.rtDelta;
  panel();refresh(d==='route');
}
document.addEventListener('DOMContentLoaded',()=>{
  document.head.insertAdjacentHTML('beforeend','<style>'+CSS+'</style>');
  box=document.createElement('div');document.body.appendChild(box);panel();
  box.addEventListener('click',e=>{e.stopPropagation();const b=e.target.closest('[data-d]');if(b)act(b.dataset.d,b.dataset.v);});
  box.addEventListener('keydown',e=>e.stopPropagation());
  let drag=null;   // 拖标题栏挪位置
  box.addEventListener('pointerdown',e=>{if(!e.target.closest('.dbg-h')||e.target.closest('button'))return;const r=box.getBoundingClientRect();drag=[e.clientX-r.left,e.clientY-r.top];box.setPointerCapture(e.pointerId);});
  box.addEventListener('pointermove',e=>{if(!drag)return;box.style.left=Math.max(0,Math.min(innerWidth-80,e.clientX-drag[0]))+'px';box.style.top=Math.max(0,Math.min(innerHeight-36,e.clientY-drag[1]))+'px';box.style.right='auto';});
  box.addEventListener('pointerup',()=>{drag=null;});
});
})();
