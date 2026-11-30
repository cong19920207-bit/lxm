import { start } from '../daily-star/page.js';
export async function mount(context) {
  const page = start(context.root.querySelector('[data-star-root]'), {
    signal: context.signal,
    navigate: (path, replace = false) => context.router.navigate(path, { replace })
  });
  return { guardLeave: page.guardLeave, unmount() {} };
}
