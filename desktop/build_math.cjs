// Rebuild only when updating MathJax. No Node runtime is needed by Attention.
// npm install --prefix build/math-tools --ignore-scripts --no-save mathjax-full@3.2.2 esbuild@0.25.12
const fs = require('node:fs')
const path = require('node:path')
const { gzipSync } = require('node:zlib')
const tools = path.join(__dirname, 'build/math-tools/node_modules')
const esbuild = require(path.join(tools, 'esbuild'))
const {outputFiles} = esbuild.buildSync({
  stdin: {resolveDir: tools, contents: `
    const {mathjax} = require('mathjax-full/js/mathjax')
    const {TeX} = require('mathjax-full/js/input/tex')
    const {SVG} = require('mathjax-full/js/output/svg')
    const {liteAdaptor} = require('mathjax-full/js/adaptors/liteAdaptor')
    const {RegisterHTMLHandler} = require('mathjax-full/js/handlers/html')
    require('mathjax-full/js/input/tex/ams/AmsConfiguration')
    require('mathjax-full/js/input/tex/boldsymbol/BoldsymbolConfiguration')
    require('mathjax-full/js/input/tex/braket/BraketConfiguration')
    require('mathjax-full/js/input/tex/cancel/CancelConfiguration')
    const adaptor = liteAdaptor()
    RegisterHTMLHandler(adaptor)
    const input = new TeX({
      packages: ['base', 'ams', 'boldsymbol', 'braket', 'cancel'],
      maxBuffer: 8192, maxMacros: 500,
      formatError: (_, error) => { throw error }
    })
    const doc = mathjax.document('', {InputJax: input, OutputJax: new SVG({fontCache:'none'})})
    module.exports = (tex, display) => {
      input.reset()
      const node = doc.convert(tex, {display, em:16, ex:8, containerWidth: 640})
      return adaptor.innerHTML(node)
    }
  `},
  banner: {js: 'var globalThis = this; var console = {log:function(){},warn:function(){},error:function(){}};'},
  bundle:true, write:false, minify:true, target:'es2016', platform:'browser',
  format:'iife', globalName:'renderFormula', legalComments:'inline',
})
const dir = path.join(__dirname, 'attention/mathjax')
fs.mkdirSync(dir, {recursive:true})
fs.writeFileSync(path.join(dir, 'tex-svg.js.gz'), gzipSync(outputFiles[0].contents, {level:9}))
fs.copyFileSync(path.join(tools, 'mathjax-full/LICENSE'), path.join(dir, 'LICENSE'))
