"""手紙が「このファイルを消して」とはっきり頼んでいるかを、ハーネスが読む。

削除の頼みは、モデルが ``delete_file`` を呼んで初めて持ち主の確認待ちに回る。モデルが呼び忘れると、
頼みは確認もされずに消える（2026-12-26 の Mac で、2 件の頼みの 2 件目を「メモに記録がない」と断ったり、
「承認を求めます」と言うだけで終わったりした）。そこで、はっきり頼まれている分はハーネスが確認待ちに入れる。

消すのは持ち主が承認した後だけなので、ここで読み違えても勝手には消えない。それでも、頼まれていない
ファイルの確認を出さないように、少しでも迷う文（条件つき、一部だけ、残す話がある、人の言葉の引用など）は
数えない。数えなかった分は、今までどおりモデルに任せる。
"""

from __future__ import annotations

import re

_ASK_TAIL = (r"(?:(?:お|と)いて|といて|とって|しまって|ちゃって)?"
             r"(?:ください|下さい|ほしい(?:です)?|欲しい(?:です)?|ちょうだい|くれ(?:る|ます|ませんか|ない)?|"
             r"もらえ(?:る|ます|ますか|ませんか)?|もらって(?:いい|も?いい)(?:です)?か?)?(?:ね|な|よ)?")
_VERB = (r"(?:消し|消去し|削除し|捨て|すて|処分し|破棄し|除去し|取り除い|取りのぞい|抹消し|撤去し)"
         r"(?:て" + _ASK_TAIL + r"|(?:といて|とって)(?:ください|ほしい|くれ|ちょうだい|もらえる)?(?:ね|な|よ)?)"
         r"|(?:消去|削除|処分|破棄|除去|抹消|撤去)(?:を|の?ほう)?(?:お願い(?:します|できますか)?|頼む|頼みます)(?:ね|な)?")
_REQUEST_RE = re.compile(r"(?:" + _VERB + r")(?=\s*(?:[。！!？?、,\n]|$))")
"""消すことを頼む言い方。文の切れ目まで続くものだけ（「消してもいい」「消してから」「消してしまった」は合わない）。"""

_JOIN_RE = re.compile(r"\s*(?:と|や|も|、|,|・|および|及び|それと|あと)+\s*")
"""並べたファイルの名前と名前の間。"""
_AFTER_NAME_RE = re.compile(r"\s*(?:という|の)?(?:ファイル)?\s*(?:を|は|も|って|、|\s)")
"""最後の名前のすぐ後。「old.md の最後の行を」「old.md 以外を」は合わない。"""
_UNSURE_GAP_RE = re.compile(
    r"[をのがに「『？?]|だけ|以外|ほか|他|たら|なら|れば|とき|場合|まえ|前|あと|後で|まだ|"
    r"て|んで|残|見|確認|読|書|直し|行|部分|中身|内容|文字|列|ところ|ない(?:で|よう)")
"""名前から「消して」までの間にあると、そのファイルを丸ごと消す頼みとは言い切れない言葉。"""
_FILLER_RE = re.compile(r"(?:使わ|要ら|いら|必要(?:が|では|じゃ)?|使ってい?)な(?:い|くなった)(?:から|ので|ため)?|不要(?:に|と)?(?:なった)?(?:な)?(?:から|ので|ため)|まとめて|あ?わせて|合わせて")
"""「もう使わないから」「まとめて」。丸ごと消す頼みの一部なので、迷う言葉としては数えない。"""
_NOUN_REQUEST_RE = re.compile(r"消去|削除(?!し)|処分(?!し)|破棄(?!し)|除去(?!し)|抹消(?!し)|撤去(?!し)")
_CONDITION_RE = re.compile(r"もし|たら|なら|れば|場合|以外|とき|ではなく|じゃなく|でなく|"
                           r"明日|あした|明後日|あさって|来週|来月|来年|今度|今夜|あとで|後で|そのうち|いつか|毎[日週月朝晩]|[0-9０-９][日時分]")
"""条件つきの頼みと、今すぐではない頼み。"""
_EITHER_RE = re.compile("\ue001\\s*(?:か|または|もしくは|あるいは)\\s*$")
"""「a.md か b.md を」。どちらのことか決まらない。"""
_KEEP_RE = re.compile(r"残[しすさせ]|消さ|消す(?:な|の(?:は|を)?(?:やめ|待))|削除しな|捨てな|やめ|待っ|取り消|取りやめ|そのまま|触ら")
_TAKE_BACK_RE = re.compile(r"やっぱ|やはり|撤回")
"""前の頼みを引っ込めるかもしれない言葉。手紙のどこかにあれば、全部をモデルに任せる。"""
_QUOTE_RE = re.compile(r"[「『\"“][^「」『』\"“”\n]*[」』\"”]")
_SENTENCE_RE = re.compile(r"[^。！!？?\n]+[。！!？?]*")
_MARK = "\ue000{}\ue001"
_MARK_RE = re.compile("\ue000(\\d+)\ue001")


def _mark_names(body: str, files: list[str]) -> str:
    """ファイルの名前を目印に置き換える。どのファイルか 1 つに決まらない名前は置き換えない。"""
    names: dict[str, list[int]] = {}
    for i, rel in enumerate(files):
        for name in {rel, rel.rsplit("/", 1)[-1]}:
            names.setdefault(name, []).append(i)
    if not names:
        return body
    # 長い名前から見る。「old.md」が「very-old.md」や「dir/old.md」の一部のときは、別のファイルの話
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    pattern = re.compile(r"(?<![A-Za-z0-9_\-./~])[「『`\"]?(?P<name>" + alt + r")(?![A-Za-z0-9_\-/]|\.[A-Za-z0-9])[」』`\"]?")

    def mark(m: re.Match[str]) -> str:
        ids = names[m.group("name")]
        return _MARK.format(ids[0]) if len(ids) == 1 else m.group(0)

    return pattern.sub(mark, body)


def files_asked_to_delete(body: str, files: list[str]) -> list[str]:
    """``files``（作業フォルダに実際にあり、手紙に名前が出てくるもの）のうち、消すようはっきり頼まれているもの。"""
    if _TAKE_BACK_RE.search(body):
        return []
    own = "\n".join(x for x in body.splitlines() if not x.lstrip().startswith((">", "＞")))  # 引用した手紙の行は読まない
    marked = _QUOTE_RE.sub("「引用」", _mark_names(own, files))
    asked: set[int] = set()
    kept: set[int] = set()
    for sentence in _SENTENCE_RE.findall(marked):
        requests = list(_REQUEST_RE.finditer(sentence))
        ends = bool(requests) and not sentence[requests[-1].end():].strip(" 　。！!？?、,")
        start = 0
        for m in requests if ends else []:  # 「消して、困っています」のように、頼みで終わらない文は数えない
            before = sentence[start:m.start()]
            if _NOUN_REQUEST_RE.match(m.group(0)):  # 「old.md の削除をお願いします」
                before = re.sub(r"の\s*$", "を", before)
            asked |= _targets(before)
            start = m.end()
        if _KEEP_RE.search(sentence):
            kept |= {int(x) for x in _MARK_RE.findall(sentence)}
    return [f for i, f in enumerate(files) if i in asked and i not in kept]


_SAYS_RE = re.compile(
    r"(?:消し|消去し|削除し|処分し|破棄し|除去し|捨て|取り除き|取り除い)(?:て(?:おき|もらい|い))?(?:ます|ました)(?!か)"
    r"|(?:削除|消去|処分|破棄)(?:する|の)?(?:手続き|操作|作業|依頼|申請)?(?:を|に|へ)?"
    r"(?:進め|始め|行い|実行し|依頼し|申請し|頼み|移り|入り)(?:ます|ました)")
"""「消します」「削除の手続きを進めます」のように、ファイルを消すと言っている文。"""
_SAYS_WAITING_RE = re.compile(r"承認を(?:求め|お?願いし|依頼し|頼み|待ち|待って(?:い)?)(?:ます|ました)|確認待ちに(?:回し|入れ|し)(?:ます|ました)")
"""「承認を求めます」。何の承認かは書かれないことがある。"""
_AFTER_APPROVAL_RE = re.compile(r"承認[^、。\n]{0,12}?(?:たら|れば|後に?|あとに?|場合は?)、?")
"""「承認が得られたら」。消す手続きの話なので、条件つきとは数えない。"""


def asks_to_delete_something(body: str) -> bool:
    """手紙に「消して」の形の頼みがあるか（何を消すのかは決めない。「消す予定の項目を教えて」は合わない）。"""
    return bool(_REQUEST_RE.search(_QUOTE_RE.sub("「引用」", body)))


def says_delete(text: str) -> bool:
    """返事が、消す・承認を頼むと言っているか。言うだけで ``delete_file`` を呼んでいない返事を見つけるのに使う。"""
    own = _QUOTE_RE.sub("「引用」", text)
    return bool(_SAYS_RE.search(own) or _SAYS_WAITING_RE.search(own))


def files_said_to_delete(text: str, files: list[str]) -> list[str]:
    """``files`` のうち、返事が丸ごと消すと言っているもの（「old.md を削除します」）。"""
    marked = _AFTER_APPROVAL_RE.sub("", _QUOTE_RE.sub("「引用」", _mark_names(text, files)))
    said: set[int] = set()
    for sentence in _SENTENCE_RE.findall(marked):
        if _KEEP_RE.search(sentence):
            continue
        start = 0
        for m in _SAYS_RE.finditer(sentence):
            said |= _targets(re.sub(r"の\s*$", "を", sentence[start:m.start()]))
            start = m.end()
    return [f for i, f in enumerate(files) if i in said]


def _targets(before: str) -> set[int]:
    """「消して」の前の部分から、消すと言われているファイルを読む。"""
    marks = list(_MARK_RE.finditer(before))
    if not marks or _CONDITION_RE.search(before):
        return set()
    last = marks[-1]
    after = _AFTER_NAME_RE.match(before, last.end())
    gap_start = after.end() if after else last.end()
    if (before[last.end():].strip() and not after) or _UNSURE_GAP_RE.search(_FILLER_RE.sub("", before[gap_start:])):
        return set()
    first = last
    found = {int(last.group(1))}
    for left, right in zip(reversed(marks[:-1]), reversed(marks[1:])):  # 続けて並べてある名前だけ
        if not _JOIN_RE.fullmatch(before[left.end():right.start()]):
            break
        found.add(int(left.group(1)))
        first = left
    return set() if _EITHER_RE.search(before[:first.start()]) else found
