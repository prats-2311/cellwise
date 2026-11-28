// Export one workbook as nodes.csv + edges.csv for Relate LOAD CSV (reuses parse.js's analyser)
const X=require('xlsx'),fs=require('fs');
const src=fs.readFileSync('parse.js','utf8'); eval(src.split('for (const file of')[0].replace("const dir = process.argv[2];",""));
const [file,outDir]=process.argv.slice(2); fs.mkdirSync(outDir,{recursive:true});
const wb=X.readFile(file,{cellFormula:true}); const names=new Set(wb.SheetNames);
const q=s=>'"'+String(s??'').replace(/"/g,'""')+'"';
const N=new Map(),E=[];
for(const sn of wb.SheetNames){const ws=wb.Sheets[sn]; for(const a in ws){ if(a[0]=='!')continue; const c=ws[a],k=sn+'!'+a;
  let lits=[]; if(c.f){const r=analyse(c.f,sn,names); lits=r.literals.filter(v=>![0,1,2,100,1000,12,24,60,365].includes(v)); r.refs.forEach(x=>E.push([x.sheet+'!'+x.a1,k]));}
  N.set(k,[k,sn,a,c.f||'',typeof c.v=='number'?c.v:'',typeof c.v=='string'?c.v.slice(0,60):'',lits.join(';')]);}}
for(const [s] of E) if(!N.has(s)) N.set(s,[s,s.split('!')[0],s.split('!')[1],'','','','']);
fs.writeFileSync(outDir+'/nodes.csv','key,sheet,addr,formula,num,text,lits\n'+[...N.values()].map(r=>r.map(q).join(',')).join('\n'));
fs.writeFileSync(outDir+'/edges.csv','src,dst\n'+E.map(r=>r.map(q).join(',')).join('\n'));
console.log(file,'nodes',N.size,'edges',E.length);
