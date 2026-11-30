export async function mountBirthday(view,{root,api}) {
  const scope=view.scope;
  if(!view.pet || view.route!=='home' || typeof api.call!=='function')return;
  try {
    const card=await api.call('/birthday');
    if(!scope.active || !card?.event_id || view.route!=='home' || view.interactions.inspect().attempt || view.photos.inspect().attempt)return;
    const panel=document.createElement('section'),date=document.createElement('h3'),note=document.createElement('p');
    panel.className='paper pet-birthday';
    date.textContent=card.date+' · 游戏内生日纪念';
    note.textContent=card.note;
    panel.append(date,note);
    scope.listen(root,'pet:render',()=>{
      if(view.route!=='birthday')return;
      root.querySelector('[data-birthday-title]').textContent=card.body;
      root.querySelector('[data-birthday-slot]').append(panel);
    });
    view.go('birthday');
  } catch (_) { /* The room stays available if the optional card cannot be read. */ }
}
