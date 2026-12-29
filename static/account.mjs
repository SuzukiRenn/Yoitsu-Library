import {returnTo} from './navigation-context.mjs?v=20261104-rankings-1';
import {installEmailLogin} from './email-login.mjs?v=20261105-nickname-1';
import {finishAccountLogin} from './account-onboarding.mjs?v=20261105-nickname-1';
export function safeNext(value, origin) {
  try {const url = new URL(value || '/', origin); return url.origin === origin && url.pathname.startsWith('/') ? url.pathname + url.search + url.hash : '/';}
  catch {return '/';}
}
export function notificationText(item) {
  const action = {reason_like:'赞同了你为', co_recommendation:'也推荐了你推荐的'}[item.kind] || '赞了你推荐的';
  return `${item.actor.display_name} ${action}《${item.work_title}》${item.kind === 'reason_like' ? '写的推荐理由' : ''}`;
}
export function friendlyRequestError(error, fallback = '网络连接失败，请稍后重试') {
  if (error && error.name === 'TypeError') return fallback;
  const message = String(error?.message || '').trim();
  if (!message || /^(failed to fetch|load failed|networkerror|fetch failed|the internet connection appears to be offline)/i.test(message)) {
    return fallback;
  }
  return message;
}
export async function accountPost(url, payload = {}) {
  let tokenResponse, response, data;
  try {
    tokenResponse = await fetch('/api/v1/csrf/', {credentials:'same-origin'});
  } catch (error) {
    throw Error(friendlyRequestError(error));
  }
  if (!tokenResponse.ok) throw Error('服务暂时不可用，请稍后重试');
  let csrf_token;
  try { ({csrf_token} = await tokenResponse.json()); }
  catch { throw Error('服务返回异常，请稍后重试'); }
  try {
    response = await fetch(url, {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/json', 'X-CSRFToken':csrf_token}, body:JSON.stringify(payload)});
  } catch (error) {
    throw Error(friendlyRequestError(error));
  }
  try { data = await response.json(); }
  catch { throw Error(response.ok ? '服务返回异常，请稍后重试' : '服务暂时不可用，请稍后重试'); }
  if (!response.ok) throw Error(data.error?.message || '请求失败，请稍后重试');
  return data;
}
export function renderRecommenders(container, work) {
  if (!Array.isArray(work.recommenders)) return;
  const slot = container.querySelector('[data-recommenders]');
  if (!slot) return;
  const doc = slot.ownerDocument, first = work.first_recommender;
  const signature = JSON.stringify([first, work.co_recommenders]);
  if(slot.dataset.people === signature)return;
  slot.dataset.people=signature;
  const expanded=Boolean(slot.querySelector('details')?.open);
  slot.replaceChildren();
  const labelNode = person => {
    if (person.reader_id) {
      const link = doc.createElement('a');
      link.className = 'reader-link';
      link.href = `/readers/${person.reader_id}/`;
      link.textContent = person.display_name;
      return link;
    }
    return doc.createTextNode(person.display_name);
  };
  if (!first) return;
  const p = doc.createElement('p');
  p.append('首次推荐：', labelNode(first), first.withdrawn ? '（已撤回）' : '');
  slot.append(p);
  if (work.co_recommenders?.length) {
    const details=doc.createElement('details'), summary=doc.createElement('summary'), ul=doc.createElement('ul');
    details.open=expanded;
    ul.tabIndex=0;
    ul.setAttribute('aria-label','共同推荐者');
    summary.textContent=`共同推荐 · ${work.co_recommenders.length} 人`;
    for (const person of work.co_recommenders) {const li=doc.createElement('li');li.append(labelNode(person));ul.append(li);}
    details.append(summary,ul);slot.append(details);
  }
}
export function installAccountMenu(doc=document, win=window) {
  const menus=[...doc.querySelectorAll('[data-account-menu]')];
  for(const menu of menus) {
    menu.addEventListener('pointerenter',()=>{if(win.matchMedia('(hover: hover)').matches)menu.open=true;});
    menu.addEventListener('pointerleave',()=>{if(win.matchMedia('(hover: hover)').matches && !menu.contains(doc.activeElement))menu.open=false;});
    menu.addEventListener('focusout',()=>win.setTimeout(()=>{if(!menu.contains(doc.activeElement))menu.open=false;},0));
  }
  doc.addEventListener('click',event=>{for(const menu of menus)if(!menu.contains(event.target))menu.open=false;});
  doc.addEventListener('keydown',event=>{
    if(event.key!=='Escape')return;
    for(const menu of menus)if(menu.open){menu.open=false;menu.querySelector('summary').focus();event.preventDefault();}
  });
}

if (typeof document !== 'undefined' && !document.documentElement.hasAttribute('data-account-installed')) {
  document.documentElement.setAttribute('data-account-installed','');
  installAccountMenu();
  const unread = document.querySelector('[data-unread-count]');
  let unreadTimer, unreadStopped=false, unreadDelay=30000;
  const refreshUnread = async () => {
    if(!unread || document.hidden || unreadStopped)return;
    try {
      const response=await fetch('/api/v1/notifications/unread/',{credentials:'same-origin',cache:'no-store'});
      if(response.status===401){unreadStopped=true;return;}
      if(!response.ok)throw Error('消息暂不可用');
      const data=await response.json();unread.textContent=String(data.unread_count);unread.hidden=!data.unread_count;unreadDelay=30000;
    } catch {unreadDelay=Math.min(unreadDelay*2,120000);}
    finally {if(!document.hidden && !unreadStopped)unreadTimer=setTimeout(refreshUnread,unreadDelay);}
  };
  if(unread){
    unreadTimer=setTimeout(refreshUnread,unreadDelay);
    document.addEventListener('visibilitychange',()=>{clearTimeout(unreadTimer);if(!document.hidden)refreshUnread();});
    window.addEventListener('pagehide',()=>{unreadStopped=true;clearTimeout(unreadTimer);});
    window.addEventListener('pageshow',()=>{if(unreadStopped){unreadStopped=false;refreshUnread();}});
  }
  const next = safeNext(new URLSearchParams(location.search).get('next') || (location.pathname==='/account/bind/'?'/account/settings/':'/'), location.origin);
  installEmailLogin(accountPost,next);
  if(document.querySelector('[data-nickname-setup]'))window.addEventListener('pageshow',event=>{if(event.persisted)location.reload();});
  const switchLink=document.querySelector('[data-auth-switch]');
  if(switchLink)switchLink.href += `?next=${encodeURIComponent(next)}`;
  for (const form of document.querySelectorAll('[data-account-form]')) form.addEventListener('submit', async event => {
    event.preventDefault(); const status=form.querySelector('[role=status]'), button=form.querySelector('button');
    const data=Object.fromEntries(new FormData(form));
    if (data.confirmation !== undefined && data.confirmation !== (data.password || data.new_password)) {status.textContent='两次输入的密码不一致';return;}
    delete data.confirmation;button.disabled=true;status.textContent='';
    try {
      const result=await accountPost(`/api/v1/account/${form.dataset.accountForm}/`, data);
      if(form.dataset.accountForm==='password') location.assign('/account/login/');
      else if(form.hasAttribute('data-legacy-login')) location.assign('/account/bind/?next='+encodeURIComponent(next));
      else if(form.hasAttribute('data-nickname-setup')) returnTo(next);
      else if(form.dataset.accountForm==='profile') location.reload();
      else finishAccountLogin(result,next);
    } catch(error) {status.textContent=error.message;} finally {button.disabled=false;}
  });
  const status = document.querySelector('#action-status');
  document.addEventListener('keydown', event => {
    if(event.key!=='Escape')return;
    for(const details of document.querySelectorAll('[data-recommenders] details[open]')) {
      details.open=false;
      if(details.contains(document.activeElement))details.querySelector('summary').focus();
    }
  });
  document.addEventListener('click', async event => {
    for(const details of document.querySelectorAll('[data-recommenders] details[open]')) {
      if(!details.contains(event.target))details.open=false;
    }
    const button=event.target.closest('[data-account-logout],[data-read],[data-read-all]');
    if(!button || button.disabled)return;button.disabled=true;
    try {
      if(button.hasAttribute('data-account-logout')) {await accountPost('/api/v1/account/logout/');location.assign('/');}
      else {await accountPost(button.hasAttribute('data-read-all') ? '/api/v1/notifications/read-all/' : '/api/v1/notifications/read/', button.dataset.read ? {ids:[Number(button.dataset.read)]}:{});location.reload();}
    } catch(error) {if(status)status.textContent=error.message;} finally {button.disabled=false;}
  });
  const restorePage=Math.min(100,Math.max(1,Number(new URLSearchParams(location.search).get('page'))||1));
  let page=1;
  const loadedIds=[...document.querySelectorAll('[data-notification]')].map(row=>Number(row.dataset.notification));
  let before=loadedIds.length ? Math.min(...loadedIds) : null;
  const more=document.querySelector('[data-more-notifications]');
  if(more) {
    const load=async append => {
      const query=append && before ? `before=${before}` : `page=${page}`;
      let response;
      try { response=await fetch(`/api/v1/notifications/?${query}`,{credentials:'same-origin',cache:'no-store'}); }
      catch (error) { throw Error(friendlyRequestError(error, '网络连接失败，消息加载未完成')); }
      if(!response.ok)throw Error('消息加载失败，请重试');
      const data=await response.json();
      if(append && data.results.length)document.querySelector('[data-notifications] .empty-state')?.remove();
      if(append)for(const item of data.results) {
        const li=document.createElement('li');li.dataset.notification=String(item.id);li.className=`notification${item.read ? '' : ' unread'}`;
        const p=document.createElement('p');p.textContent=notificationText(item);
        const note=document.createElement('p');note.className='section-note';note.textContent=`${item.activity_title || '公共书架'} · ${new Date(item.created_at).toLocaleString()}`;
        const actions=document.createElement('div');actions.className='notification-actions';
        const a=document.createElement('a');a.className='primary notification-action';a.textContent='查看作品';a.href=item.url;a.setAttribute('data-notification-work','');
        actions.append(a);li.append(p,note,actions);
        if(!item.read){const b=document.createElement('button');b.type='button';b.dataset.read=String(item.id);b.className='reason-link notification-action';b.textContent='标为已读';actions.append(b);}
        document.querySelector('[data-notifications]').append(li);
      }
      if(append && data.results.length)before=data.results.at(-1).id;
      more.hidden=append ? !data.has_more : !before || document.querySelectorAll('[data-notification]').length>=data.total;
      const current=new URL(location.href);
      if(page>1){current.searchParams.set('page',String(page));history.replaceState(history.state,'',current.href);}
    };
    more.disabled=true;
    (async()=>{
      try {await load(false);while(page<restorePage && !more.hidden){page++;try{await load(true);}catch(error){page--;throw error;}}}
      catch(error){status.textContent=error.message;more.hidden=false;}
      finally {more.disabled=false;document.querySelector('[data-notifications]').removeAttribute('data-navigation-loading');document.dispatchEvent(new CustomEvent('booklist:navigation-ready'));}
    })();
    more.addEventListener('click',async()=>{more.disabled=true;page++;try{await load(true);}catch(error){page--;status.textContent=error.message;}finally{more.disabled=false;}});
  }
}

if (typeof document !== 'undefined' && !document.documentElement.hasAttribute('data-profile-visibility-installed')) {
  document.documentElement.setAttribute('data-profile-visibility-installed','');
  const profileToggle=document.querySelector('[data-profile-public-toggle]');
  const profileLabel=document.querySelector('[data-profile-visibility-label]');
  const profileLink=document.querySelector('[data-profile-public-link]');
  const actionStatus=document.querySelector('#action-status');
  const readerId=Number(document.body?.dataset.readerId);
  if(profileToggle && readerId){
    let statusTimer=null;
    const showStatus=text=>{
      if(!actionStatus)return;
      clearTimeout(statusTimer);
      actionStatus.textContent=text;
      if(text)statusTimer=setTimeout(()=>{actionStatus.textContent='';},4000);
    };
    const paintProfileToggle=enabled=>{
      profileToggle.setAttribute('aria-pressed',String(enabled));
      if(profileLabel)profileLabel.textContent=enabled?'公开主页：已开启':'公开主页：已关闭';
    };
    profileToggle.addEventListener('click',async()=>{
      if(profileToggle.disabled)return;
      const current=profileToggle.getAttribute('aria-pressed')==='true';
      const wanted=!current;
      profileToggle.disabled=true;
      showStatus('');
      try{
        const result=await accountPost('/api/v1/account/profile/visibility/',{account_id:readerId,public_profile:wanted});
        const enabled=Boolean(result.public_profile);
        paintProfileToggle(enabled);
        profileToggle.classList.remove('state-updated');
        void profileToggle.offsetWidth;
        profileToggle.classList.add('state-updated');
        if(profileLink){
          profileLink.href=result.reader_url;
          profileLink.hidden=!enabled;
          if(enabled){
            profileLink.classList.remove('count-updated');
            void profileLink.offsetWidth;
            profileLink.classList.add('count-updated');
          }
        }
      }catch(error){
        paintProfileToggle(current);
        showStatus(friendlyRequestError(error));
      }finally{profileToggle.disabled=false;}
    });
  }
}
