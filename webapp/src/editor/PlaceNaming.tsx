import { ListField, Text } from './fields';
import { charName, type World } from './model';

/** What people call a place, whose it is and its floor: the engine reads these in "sang phòng Ánh", "xuống lầu". */
export function PlaceNaming({ w, edit, id }: { w: World; edit: (fn: (w: World) => void) => void; id: string }) {
  const node = w.locations[id];
  const owners: string[] = Array.isArray(node.owners) ? node.owners : [];
  const people: [string, string][] = [['user', w.user?.name || 'Người chơi'], ...Object.keys(w.characters || {}).map(c => [c, charName(w, c)] as [string, string])];
  const toggle = (who: string) => edit(x => {
    const next = owners.includes(who) ? owners.filter(o => o !== who) : [...owners, who];
    if (next.length) x.locations[id].owners = next;
    else delete x.locations[id].owners;
  });
  return (
    <>
      <div className="ed-grid">
        <ListField label="Tên gọi khác" sep="," value={node.aliases} placeholder="quán cô Năm, quán cũ"
          hint="Cách bạn hay gọi nơi này khi chơi, cách nhau bằng dấu phẩy."
          onChange={v => edit(x => { if (v.length) x.locations[id].aliases = v; else delete x.locations[id].aliases; })} />
        <Text label="Tầng" type="number" value={node.level ?? ''} placeholder="tự đọc từ tên"
          hint="0 là tầng trệt, 1 là lầu 1. Dùng cho “lên lầu”, “xuống lầu”."
          onChange={v => edit(x => { if (v.trim() === '') delete x.locations[id].level; else x.locations[id].level = Math.round(+v) || 0; })} />
      </div>
      <div className="ed-field" role="group" aria-label="Phòng hay nhà của ai">
        <span>Phòng / nhà của ai</span>
        <div className="toggle-chips">
          {people.map(([who, name]) => (
            <button key={who} type="button" aria-pressed={owners.includes(who)} onClick={() => toggle(who)}>{name}</button>
          ))}
        </div>
        <small>Để trống thì engine tự đọc từ tên, ví dụ “Phòng của Ánh”.</small>
      </div>
    </>
  );
}
