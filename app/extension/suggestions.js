// 입력만으로는 저장하지 않는다. 제안은 현재 패널에만 두고 화면을 떠나면 버린다.
function suggestEdit(list, r, value, saveEdit, say) {
  if (!r) return;
  const sjh = r.sjh;
  const previous = [...list.children].find((el) => el.dataset.field === sjh);
  previous?.remove();
  if (!value || !r.label || r.kind === "essay" || ["password", "file", "checkbox"].includes(r.type)) return;
  if (/비밀|password|주민|외국인\s*등록|계좌|카드\s*번호|인증\s*번호|보안\s*문자/i.test(r.label)) return;
  const box = document.createElement("div");
  box.dataset.field = sjh;
  box.className = "banner";
  const title = document.createElement("p");
  title.textContent = [r.section, r.key_label || r.label, value].filter(Boolean).join(" · ");
  const save = document.createElement("button");
  save.className = "link";
  save.textContent = "장부에 반영";
  const skip = document.createElement("button");
  skip.className = "link";
  skip.textContent = "무시";
  skip.onclick = () => box.remove();
  save.onclick = async () => {
    save.disabled = skip.disabled = true;
    try {
      const j = await saveEdit({label: r.label, name: r.name, section: r.section, key: r.key, target: r.target,
        nth: r.row_no || 0, value, kind: r.kind, type: r.type, confirmed: true});
      if (!box.isConnected) return;
      say(j.key ? "장부에 반영했어요." : j.kept ? "다음 지원서에서 쓸 수 있게 기억했어요." : "새로 저장한 정보가 없어요.");
      box.remove();
    } catch (e) {
      save.disabled = skip.disabled = false;
      say(e.message);
    }
  };
  box.append(title, save, " · ", skip);
  list.append(box);
}
