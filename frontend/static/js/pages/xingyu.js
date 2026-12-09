import { start } from '../daily-star/page.js';
import { mountContentBubble } from '../app/content-bubble.js';
export async function mount(context) {
  await mountContentBubble(context);
  if (!context.valid()) return { unmount() {} };
  const page = start(context.root.querySelector('[data-star-root]'), {
    signal: context.signal, restored:['pop','resume'].includes(context.reason) ? context.state?.starReading : null,
    identityChanged:['auth','unauthorized'].includes(context.reason),
    navigate: (path, replace = false) => context.router.navigate(path, { replace })
  });
  return { guardLeave: page.guardLeave, captureState:page.captureState, unmount() {} };
}
