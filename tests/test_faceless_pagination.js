
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'..');
const html=fs.readFileSync(path.join(root,'index.html'),'utf8');
const dataPath=process.argv[2]||path.join(root,'data.json');
const raw=JSON.parse(fs.readFileSync(dataPath,'utf8'));
const between=(a,b)=>html.slice(html.indexOf(a),html.indexOf(b,html.indexOf(a)+a.length));
const el={},container={innerHTML:'',querySelectorAll:()=>[]},grid={innerHTML:'',querySelectorAll:()=>[],insertAdjacentElement:()=>{}},handlers={};
const domIds=new Set(['channelsContainer','chLoadMoreBtn','chShowAllBtn','resultsMeta','videoGrid','loadMoreWrap','loadMoreBtn','btnChFullDb','btnVideoFullDb','btnChNewest','btnChLatestAdded','baselineMode','sortSelect','chSearchInput','searchInput','chUnverified','videoUnverified','chUnverifiedMore','videoUnverifiedMore']);
const make=id=>({innerHTML:'',value:id==='baselineMode'?'long':'',style:{},classList:{remove(){},toggle(){},contains(){return false}},addEventListener:(k,f)=>handlers[id+':'+k]=f,querySelectorAll:()=>[]});
const document={getElementById(id){if(id==='channelsContainer')return container;if(id==='videoGrid')return grid;return domIds.has(id)?el[id]??=make(id):null},querySelectorAll:()=>[],createElement:()=>make('temp')};
const ctx={document,console,escapeHtml:s=>String(s??''),fmtNum:String,fmtDuration:String,fmtDate:String,fmtAge:String,renderNicheIntel(){},setActive(){},renderChannelShowcaseCard:(c,vs)=>'<div data-id="'+c.channel_id+'" data-mult="'+ctx.channelOutlier(vs)+'"></div>',isChannelSaved:()=>false};
vm.createContext(ctx);
vm.runInContext(between('const state = {','function fmtNum(')+between('const chState = {','function buildSparklineSvg(')+between('function establishedOpportunityCategory(','function renderChannelShowcaseCard(')+between('function dashboardData(raw)','document.getElementById("baselineMode").addEventListener')+between('function unverifiedPanel(','document.getElementById("chSearchInput")?.addEventListener')+between('function renderVideos()','function renderNicheFocusBanner(')+';this.st=state;this.cs=chState;',ctx);
// Legacy dataset: explicitly remove prior status to simulate first deployment.
for(const x of [...raw.channels,...raw.videos]) for(const k of ['faceless_status','faceless_verified','faceless_ok','faceless','is_faceless','model','host']) delete x[k];
ctx.st.rawData=raw;ctx.st.data=ctx.dashboardData(raw);
assert.equal(ctx.st.language,'English');assert.equal(ctx.cs.language,'English');assert(ctx.st.opportunityOnly&&ctx.cs.opportunityOnly);assert(!ctx.st.balanced&&!ctx.cs.balanced);
ctx.renderBaselines(ctx.st.data.channels);ctx.renderVideos();
assert(container.innerHTML.includes('Unverified faceless channels'));assert(grid.innerHTML.includes('Unverified faceless videos'));
const rankCh=[...container.innerHTML.matchAll(/data-mult="([0-9.]+)"/g)].map(m=>Number(m[1]));
const rankV=[...grid.innerHTML.matchAll(/badge-mult[^>]*>([0-9.]+)x/g)].map(m=>Number(m[1]));
assert(rankCh.length>0&&rankV.length>0);
for(const ranks of [rankCh,rankV]) assert(ranks.every((m,i)=>i===0||ranks[i-1]>=m),ranks);
assert(!container.innerHTML.includes('UC3fOzMSxcmCXZLmAM9vy1IQ'));
for(const m of container.innerHTML.matchAll(/data-id="([^"]+)"/g)) assert(!ctx.establishedOpportunityCategory(ctx.st.data.channels.find(c=>c.channel_id===m[1])));
assert(!grid.innerHTML.includes('rKqTnHGKpGc'));
assert(!container.innerHTML.includes('UCbtmDYz9-FRwz68ONtc2sAw'));assert(!grid.innerHTML.includes('jXKsil6RGnA'));
assert.equal(ctx.classifyFacelessUi({channel_id:'UC3fOzMSxcmCXZLmAM9vy1IQ',faceless_status:'CONFIRMED'}),'REJECTED');
console.log('TOP_OUTLIERS_DESCENDING',rankCh.slice(0,5),rankV.slice(0,5));
console.log('English legacy channels' ,container.innerHTML.match(/Showing \d+ of \d+; these are leads/)[0]);console.log('English legacy videos',grid.innerHTML.match(/Showing \d+ of \d+; these are leads/)[0]);
const chTotal=Number(container.innerHTML.match(/Showing 60 of (\d+)/)[1]); const vTotal=Number(grid.innerHTML.match(/Showing 60 of (\d+)/)[1]);
if(chTotal>60) handlers['chUnverifiedMore:click']();if(vTotal>60) handlers['videoUnverifiedMore:click']();
assert(container.innerHTML.includes('Showing '+Math.min(120,chTotal)+' of'));assert(grid.innerHTML.includes('Showing '+Math.min(120,vTotal)+' of'));
console.log('Pagination up to 120 for both lists');
const ko={id:'Ck5RhY7L9og',title:'\uae00\ub85c\ubc8c \ud1a0\ud06c \ud074\ub7fd',language:'Korean'};
assert.equal(ctx.classifyFacelessUi(ko),'REJECTED');
let conf=ctx.st.data.videos.find(x=>ctx.classifyFacelessUi(x)==='UNVERIFIED'&&x.age_days<=30&&x.language==='English'&&x.channel_age_days<=180&&x.channel_subs>0&&x.channel_subs<=25000&&!ctx.establishedOpportunityCategory(x));conf.faceless_status='CONFIRMED';
let ch=ctx.st.data.channels.find(x=>x.channel_id===conf.channel_id);ch.faceless_status='CONFIRMED';ctx.renderBaselines(ctx.st.data.channels);ctx.renderVideos();
assert(container.innerHTML.includes('Unverified faceless channels'));assert(grid.innerHTML.includes('Unverified faceless videos'));assert(!grid.innerHTML.includes('Ck5RhY7L9og'));
assert(container.innerHTML.includes('data-id="'+ch.channel_id+'"'));
console.log('Mixed confirmed/unverified/rejected fixture OK');
ctx.st.language="All";ctx.cs.language="All";ctx.st.opportunityOnly=false;ctx.cs.opportunityOnly=false;ctx.renderBaselines(ctx.st.data.channels);ctx.renderVideos();
console.log('Full multilingual legacy lists remain accessible');
// Explicit category selection must override only the default established-format suppression.
ctx.cs.opportunityOnly=true;ctx.st.opportunityOnly=true;ctx.cs.language="English";ctx.st.language="English";
for(const cat of ["AI Drama","Bodycam"]){
 ctx.cs.category=cat;ctx.st.category=cat;ctx.renderBaselines(ctx.st.data.channels);ctx.renderVideos();
 assert(container.innerHTML.includes('Unverified faceless channels')&&!container.innerHTML.includes('No channels match your filters.'));
 assert(grid.innerHTML.includes('Unverified faceless videos')&&!grid.innerHTML.includes('No videos match the current filters.'));
 console.log('EXPLICIT_CATEGORY_WORKS',cat,container.innerHTML.match(/Unverified faceless channels \(\d+\)/)[0],grid.innerHTML.match(/Unverified faceless videos \(\d+\)/)[0]);
}
assert.equal(ctx.classifyFacelessUi({title:"Why Brian Cox Studies Gravity"}),"UNVERIFIED");
assert.equal(ctx.classifyFacelessUi({title:"Gravity | Brian Cox Documentary"}),"REJECTED");
assert.equal(ctx.classifyFacelessUi({title:"Water",description:"#NakedScience"}),"REJECTED");
console.log("BROADCAST_METADATA_SCREEN_PASS");
