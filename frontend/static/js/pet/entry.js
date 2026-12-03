import {startPet} from './page.js';
import {createPetApi,createPetRelease} from './api.js';
export function mount(context){
 const {root,scope,services}=context;
 const api=createPetApi({signal:context.signal,request:(path,options)=>services.auth.request(
  options.method,path,options.body?JSON.parse(options.body):undefined,
  {signal:options.signal,isCurrent:context.valid,authPolicy:'silent-visitor'}
 )});
 const original=services.auth.requestContext({routeCurrent:()=>true});api.release=createPetRelease({token:original.token,request:services.auth.fetcher});
 const petRoot=root.querySelector('[data-pet-root]');
 const view=startPet({
  root:petRoot,scope,api,principalId:context.principalId,
  // The standalone modal saves the token in this tab; refresh notifies the pet page's AuthService.
  login:()=>window.openLoginModal({onSuccess:()=>services.auth.refresh()}),
  onHome:()=>context.router.navigate('/pages/index.html'),
 });
 function show(){
  const p=view.pet;
  root.classList.toggle('pet-maintenance',p?.interactions_enabled===false);
  const notice=root.querySelector('[data-pet-maintenance]');notice.hidden=p?.interactions_enabled!==false;
 }
 scope.listen(petRoot,'pet:render',show);show();
 scope.interval(async()=>{if(document.hidden||view.route!=='home'||!view.pet||view.scene.inspect().phase!=='idle'||view.interactions?.inspect().attempt||view.photos?.inspect().attempt)return;try{const p=await api.read();if(context.valid()&&p&&p.record_version>=view.pet.record_version)view.setPet(p);}catch(_){}},30000);
 return {unmount:()=>view.unmount(),inspect:()=>view};
}
