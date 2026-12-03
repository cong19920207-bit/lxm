import { mount as mountPet } from '../pet/entry.js';
import { mountContentBubble } from '../app/content-bubble.js';

export async function mount(context) {
  await mountContentBubble(context);
  if (!context.valid()) return { unmount() {} };
  return mountPet(context);
}
