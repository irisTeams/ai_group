<template><main class="page page-loading" aria-busy="true" role="status"><span class="loading-text">正在加载页面…</span><div class="page-head" aria-hidden="true"><span class="skeleton heading" /><span class="skeleton description" /></div><div class="page-body" aria-hidden="true"><span v-for="n in 4" :key="n" class="skeleton row" /></div></main></template>
<style scoped>
.loading-text { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }.skeleton { display: block; background: var(--gray-100); border-radius: 5px; animation: page-pulse 1.8s ease-in-out infinite; }.heading { width: 130px; height: 28px; }.description { width: min(270px, 85%); height: 12px; margin-top: 18px; }.row { width: 100%; height: 36px; margin: 20px 0; }.row:nth-child(even) { width: 72%; }
@keyframes page-pulse { 50% { opacity: .45; } } @media(prefers-reduced-motion:reduce) { .skeleton { animation: none; } }
</style>
