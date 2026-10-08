/** 跳转转场：幕布先盖屏 1s 再跳（index.html/shell.html 内联提供 __loadingIn），无幕布环境直接跳 */
export function loadingNav(url: string) {
  const w = window as typeof window & { __loadingIn?: (url: string) => void };
  let destination = url;
  try {
    const target = new URL(url, window.location.href);
    if (target.origin === window.location.origin && target.pathname === "/") {
      target.searchParams.set("__yzh_home_return", "1");
      destination = `${target.pathname}${target.search}${target.hash}`;
      try { sessionStorage.setItem("yinzheng:home-reveal-ready", "1"); } catch { /* URL 标记仍可完成返场 */ }
    }
  } catch { /* storage may be unavailable in private browsing */ }
  if (typeof w.__loadingIn !== "function") { window.location.href = destination; return; }
  w.__loadingIn(destination);
}
