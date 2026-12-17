// Connect only to the disposable WebView2 profile created by smoke.ps1.
const {chromium} = require('playwright-core')
const assert = require('node:assert/strict')

async function check(port) {
  const browser = await chromium.connectOverCDP('http://127.0.0.1:' + port, {timeout:15000})
  try {
    const context = browser.contexts()[0]
    const page = context.pages()[0] || await context.waitForEvent('page', {timeout:15000})
    page.setDefaultTimeout(15000)
    await page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\/$/)
    await page.locator('.fp-prompt textarea').waitFor()
    await page.locator('.main-nav').getByText('协作工作台',{exact:true}).click()
    const workbench = page.frameLocator('iframe[title="代码工作台"]')
    await workbench.getByText('FlowPilot Studio', {exact:true}).waitFor()
    await workbench.getByRole('button', {name:'拆解生成流程图', exact:true}).waitFor()
    await workbench.getByLabel('供应商与规划器选择').waitFor()
    await workbench.getByLabel('模型选择').waitFor()
    await page.locator('.main-nav').getByText('项目',{exact:true}).click()
    await page.getByRole('button',{name:'新建项目', exact:true}).click()
    await page.getByLabel('新项目名称').fill('Desktop smoke test')
    await page.locator('dialog[open] button[type=submit]').click()
    await page.locator('.fp-work[aria-hidden=false] button[aria-label="保存工作流"]').first().waitFor()
    const address = new URL(page.url())
    const get = async name => (await context.request.get(address.origin + '/api/' + name)).json()
    const catalog = await get('tools')
    assert.ok(catalog.read && catalog.report)
    assert.ok((await get('projects')).some(p => p.name === 'Desktop smoke test'))
    console.log(address.port)
  } finally {
    await browser.close()
  }
}
check(process.argv[2]).catch(error => { console.error(error); process.exitCode = 1 })
