import { publicArt } from './public-art.js';

// These two motifs are the approved lxm-night-v1 images used in the design.
// The existing gateway rechecks deck/card visibility on every request.
const privateMotifs = {
  'private/back': '/api/daily-star/assets/lxm-night-v1/back/d9930983d8d09a270faf46f6',
  'private/moon': '/api/daily-star/assets/lxm-night-v1/major-18/086fc881e98c78627b836bdf'
};

export function art(name) {
  if (name.startsWith('icon/') || name.startsWith('tarot/mask-')) {
    return new URL('../../images/daily-star/' + name + '.svg', import.meta.url).href;
  }
  if (name === 'nebula-full') return publicArt.nebula;
  return publicArt[name] || privateMotifs[name];
}
