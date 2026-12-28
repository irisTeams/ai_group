import { expect, type Page } from '@playwright/test'

export async function selectSettings(page: Page, label: string) {
  const mobile = page.getByRole('combobox', { name: '设置分类', exact: true })
  if (await mobile.isVisible()) {
    await mobile.click()
    await page.getByRole('option', { name: label, exact: true }).click()
  } else {
    await page.getByRole('navigation', { name: '设置分类' }).getByRole('button', { name: label, exact: true }).click()
  }
  await expect(page.locator('.settings-content .page-title')).toHaveText(label)
}

export async function openSettings(page: Page, label: string) {
  if (!(await page.locator('.settings-workspace').isVisible())) {
    const sidebar = page.locator('.sidebar')
    if (await sidebar.evaluate(el => el.classList.contains('collapsed'))) await page.getByRole('button', { name: '展开侧栏', exact: true }).click()
    await page.locator('.sidebar-footer').getByRole('button', { name: '设置', exact: true }).click()
    await expect(page.locator('.settings-workspace')).toBeVisible()
  }
  await selectSettings(page, label)
}
