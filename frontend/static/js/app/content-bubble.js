// The page owns the floating controls. AudioService keeps the same player across routes.
export async function mountContentBubble(context) {
  const { resources, shared, audio } = context.services;
  await context.scope.adopt(resources.style('css/bgm.css'), release => release());
  for (const name of ['bgm-record', 'bgm-bubble']) {
    if (!context.valid()) return;
    await shared.script('js/' + name + '.js');
  }
  if (!context.valid()) return;
  const bubble = window.BgmBubble.mount(audio.attachPage(context, 'content'));
  if (bubble) context.cleanup(() => bubble.destroy());
}
