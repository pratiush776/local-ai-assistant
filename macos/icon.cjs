// Render the same vector used on the web at every Dock size.
const sharp = require('../web/node_modules/sharp')
const fs = require('node:fs')
const path = require('node:path')
const icon = fs.readFileSync(path.join(__dirname,'../web/public/icon.svg'))
const out = process.argv[2]
async function render() {
  fs.mkdirSync(out, {recursive: true})
  for (const px of [16,32,128,256,512]) {
    for (const scale of [1,2]) {
      const size = px*scale
      const art = await sharp(icon, {density: 256}).resize(Math.round(size*.86)).png().toBuffer()
      await sharp({create: {width:size,height:size,channels:4,background:'#00000000'}})
        .composite([{input:art,gravity:'centre'}]).png()
        .toFile(path.join(out, 'icon_'+px+'x'+px+(scale===2?'@2x':'')+'.png'))
    }
  }
}
render().catch(e=>{console.error(e);process.exitCode=1})
