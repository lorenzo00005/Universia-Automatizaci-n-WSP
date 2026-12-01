// Regenera las imágenes del README: node docs/img/fuente/capturar.js "$PWD/docs/img/fuente/maquetas.html" docs/img
const {chromium}=require('playwright');
(async()=>{const b=await chromium.launch();const p=await b.newPage({deviceScaleFactor:2,viewport:{width:1400,height:900}});
await p.goto('file://'+process.argv[2]);await p.waitForTimeout(500);
for(const id of ['hero','trio','planes','pasos','panel']){await p.locator('#'+id).screenshot({path:process.argv[3]+'/'+id+'.png',omitBackground:true});}
await b.close();})();
