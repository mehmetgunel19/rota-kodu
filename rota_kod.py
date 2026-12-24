"""ROTA KODU - kod bloklarını dizip robotu labirentten çıkar.

Kurulum (bir kez):   py -m pip install pillow
Çalıştırma:          py rota_kod.py
Tüm bölümler açık:   py rota_kod.py --test
Bölüm kontrolü:      py rota_kod.py --kontrol
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
import traceback
from dataclasses import dataclass, field
from itertools import count as _counter
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
except ImportError:
    raise SystemExit("Pillow kurulu değil. Terminale şunu yaz:  py -m pip install pillow")


# ==========================================================================
# BLOK MODELİ
# ==========================================================================
FORWARD = "forward"
BACK = "back"
LEFT = "left"
RIGHT = "right"
REPEAT = "repeat"
UNTIL = "until"
IF = "if"

CONTAINERS = (REPEAT, UNTIL, IF)
MIN_REPEAT, MAX_REPEAT = 1, 20

_ids = _counter(1)


@dataclass(eq=False)
class Block:
    kind: str
    count: int = 3                      # yalnızca "Tekrarla" için
    body: list = field(default_factory=list)
    orelse: list = field(default_factory=list)  # yalnızca "Değilse" kısmı
    uid: int = field(default_factory=lambda: next(_ids))

    @property
    def is_container(self) -> bool:
        return self.kind in CONTAINERS


def count_blocks(program: list) -> int:
    return sum(1 + count_blocks(b.body) + count_blocks(b.orelse) for b in program)


def find_block(program: list, block: Block):
    """Bloğun bulunduğu listeyi ve sırasını döndürür; yoksa None."""
    for index, item in enumerate(program):
        if item is block:
            return program, index
        for children in (item.body, item.orelse):
            found = find_block(children, block)
            if found:
                return found
    return None


def remove_block(program: list, block: Block):
    """Bloğu çıkarır ve (liste, sıra) döndürür; geri koymak için kullanılır."""
    found = find_block(program, block)
    if found:
        lst, index = found
        del lst[index]
    return found


def build_program(spec: list) -> list:
    """Kısa yazımdan program üretir.

    "F" ileri, "B" geri, "L" sol, "R" sağ,
    ("repeat", n, [...]), ("until", [...]), ("if", [açıksa], [değilse])
    """
    simple = {"F": FORWARD, "B": BACK, "L": LEFT, "R": RIGHT}
    program = []
    for item in spec:
        if isinstance(item, str):
            program.append(Block(simple[item]))
        elif item[0] == "repeat":
            program.append(Block(REPEAT, count=item[1], body=build_program(item[2])))
        elif item[0] == "until":
            program.append(Block(UNTIL, body=build_program(item[1])))
        elif item[0] == "if":
            program.append(Block(IF, body=build_program(item[1]), orelse=build_program(item[2])))
        else:
            raise ValueError(f"Bilinmeyen blok: {item!r}")
    return program


def take(items: list, n: int) -> tuple:
    """Programın ilk n bloğu (dıştan içe, yukarıdan aşağı): (liste, artan n)."""
    out = []
    for block in items:
        if n <= 0:
            break
        copy = Block(block.kind, block.count)
        copy.body, n = take(block.body, n - 1)
        copy.orelse, n = take(block.orelse, n)
        out.append(copy)
    return out, n


# ==========================================================================
# YORUMLAYICI
# ==========================================================================
# Yönler: 0 kuzey, 1 doğu, 2 güney, 3 batı
DIRECTIONS = [(0, -1), (1, 0), (0, 1), (-1, 0)]
STEP_LIMIT = 500

MOVE, TURN, BUMP, CHECK, WIN, FAIL = "move", "turn", "bump", "check", "win", "fail"


@dataclass
class Event:
    type: str
    block: Block | None = None
    x: int = 0
    y: int = 0
    heading: int = 0
    delta: tuple = (0, 0)       # çarpma yönü
    turn: int = 0               # -1 sol, +1 sağ
    result: bool = False        # koşul sonucu
    message: str = ""
    coin: bool = False          # bu harekette para alındı mı
    left: int = 0               # kalan para sayısı


class _Stop(Exception):
    def __init__(self, event: Event):
        super().__init__(event.type)
        self.event = event


class Runner:
    def __init__(self, program: list, maze, step_limit: int = STEP_LIMIT):
        self.program = program
        self.maze = maze
        self.limit = step_limit
        self.x, self.y = maze.start
        self.heading = maze.heading
        self.steps = 0
        self.checks = 0
        self.coins_left = set(maze.coins)
        self.visited_exit = False   # kilitli kapıya uğradı mı

    def _event(self, kind: str, block=None, **extra) -> Event:
        return Event(kind, block, self.x, self.y, self.heading,
                     left=len(self.coins_left), **extra)

    def run(self):
        if not self.program:
            yield self._event(FAIL, message="Program boş. Soldan bir blok sürükleyip başla!")
            return
        try:
            yield from self._run_list(self.program)
        except _Stop as stop:
            yield stop.event
            return
        left = len(self.coins_left)
        if left and self.visited_exit:
            message = f"Kapı kilitli kaldı: {left} altın daha toplaman gerekiyor."
        elif left:
            message = f"Program bitti; {left} altın ve çıkış seni bekliyor."
        else:
            message = "Program bitti ama çıkışa varamadın. Az kaldı, birkaç blok daha ekle!"
        yield self._event(FAIL, message=message)

    def _run_list(self, items: list):
        for block in items:
            yield from self._run_block(block)

    def _run_block(self, block: Block):
        kind = block.kind
        if kind in (FORWARD, BACK):
            self._count_step(block)
            dx, dy = DIRECTIONS[self.heading]
            if kind == BACK:
                dx, dy = -dx, -dy
            if not self.maze.is_open(self.x + dx, self.y + dy):
                raise _Stop(self._event(BUMP, block, delta=(dx, dy),
                                        message="Güm! Orada duvar var. "
                                                "Yönünü kontrol edip tekrar dene."))
            self.x, self.y = self.x + dx, self.y + dy
            coin = (self.x, self.y) in self.coins_left
            self.coins_left.discard((self.x, self.y))
            at_exit = (self.x, self.y) == self.maze.exit
            self.visited_exit |= at_exit
            yield self._event(MOVE, block, coin=coin)
            if at_exit and not self.coins_left:
                raise _Stop(self._event(WIN, block))
        elif kind in (LEFT, RIGHT):
            self._count_step(block)
            turn = -1 if kind == LEFT else 1
            self.heading = (self.heading + turn) % 4
            yield self._event(TURN, block, turn=turn)
        elif kind == REPEAT:
            for _ in range(block.count):
                self._count_check(block)
                yield from self._run_list(block.body)
        elif kind == UNTIL:
            while True:
                self._count_check(block)
                before = self.steps
                yield from self._run_list(block.body)
                if self.steps == before:
                    raise _Stop(self._event(FAIL, block, message=(
                        "Döngünün içinde robot hiç kıpırdamıyor. "
                        "İçine bir hareket bloğu ekle.")))
        elif kind == IF:
            self._count_check(block)
            dx, dy = DIRECTIONS[self.heading]
            is_open = self.maze.is_open(self.x + dx, self.y + dy)
            yield self._event(CHECK, block, result=is_open)
            yield from self._run_list(block.body if is_open else block.orelse)

    def _count_step(self, block):
        self.steps += 1
        if self.steps > self.limit:
            self.steps = self.limit
            raise _Stop(self._event(FAIL, block, message=(
                f"{self.limit} adım doldu. Robot aynı yerde dönüyor olabilir; "
                "döngünü gözden geçir.")))

    def _count_check(self, block):
        self.checks += 1
        if self.checks > self.limit * 4:
            raise _Stop(self._event(FAIL, block, message=(
                "Döngü çok uzun sürdü. İç içe döngüleri sadeleştirmeyi dene.")))


def simulate(program: list, maze) -> tuple[bool, int]:
    """Programı animasyonsuz çalıştırır: (kazandı mı, adım sayısı)."""
    runner = Runner(program, maze)
    last = None
    for last in runner.run():
        pass
    return last is not None and last.type == WIN, runner.steps


# ==========================================================================
# BÖLÜMLER (10 adet, örnek çözümleriyle)
# ==========================================================================
NORTH, EAST, SOUTH, WEST = 0, 1, 2, 3


class Maze:
    def __init__(self, grid: tuple, heading: int):
        self.grid = grid
        self.heading = heading
        self.rows = len(grid)
        self.cols = len(grid[0])
        coins = []
        for y, row in enumerate(grid):
            for x, char in enumerate(row):
                if char == "S":
                    self.start = (x, y)
                elif char == "E":
                    self.exit = (x, y)
                elif char == "C":
                    coins.append((x, y))
        self.coins = frozenset(coins)

    def is_open(self, x: int, y: int) -> bool:
        return 0 <= x < self.cols and 0 <= y < self.rows and self.grid[y][x] != "#"


@dataclass(frozen=True)
class Level:
    number: int
    name: str
    group: str
    difficulty: int          # 1-5, bölüm kartındaki kırmızı bar
    par: int                 # 3 yıldız için en fazla blok
    heading: int
    grid: tuple
    kinds: tuple             # paletteki bloklar
    new_block: str | None    # ilk kez açılan blok (eğitim balonu)
    hint: str
    solution: tuple

    @property
    def coin_count(self) -> int:
        return sum(row.count("C") for row in self.grid)

    def maze(self) -> Maze:
        return Maze(self.grid, self.heading)

    def stars(self, used: int) -> int:
        if used <= self.par:
            return 3
        return 2 if used <= self.par + 2 else 1


_F = (FORWARD,)
_TURNS = (FORWARD, LEFT, RIGHT)
_MOVES = (FORWARD, BACK, LEFT, RIGHT)
_REPEAT = _MOVES + (REPEAT,)
_UNTIL = _REPEAT + (UNTIL,)
_ALL = _UNTIL + (IF,)

# Sağ duvarı takip et
_RIGHT_HAND = ("until", ["R", ("if", ["F"], ["L", ("if", ["F"], ["L"])])])
# Duvara kadar yürü (en çok 3 kare)
_TO_WALL = ("repeat", 3, [("if", ["F"], [])])

LEVELS = (
    Level(1, "İlk Adım", "Hareketler", 1, 3, EAST,
          ("#####",
           "#####",
           "SCCE#",
           "#####",
           "#####"),
          _F, FORWARD, "Altınları toplayıp kapıya ulaş.",
          ("F", "F", "F")),
    Level(2, "Köşe Başı", "Hareketler", 1, 8, EAST,
          ("#####",
           "#####",
           "##.CE",
           "##.##",
           "S.C##"),
          _TURNS, LEFT, "Köşelerde robotun yönünü çevir.",
          ("F", "F", "L", "F", "F", "R", "F", "F")),
    Level(3, "Geri Vites", "Hareketler", 2, 6, EAST,
          ("######",
           "#E####",
           "#C####",
           "#.C.S#",
           "######"),
          _MOVES, BACK, "Robot duvara bakıyor. Geri gitmek işine yarar.",
          ("B", "B", "B", "L", "F", "F")),
    Level(4, "Uzun Koridor", "Döngüler", 2, 5, EAST,
          ("######E",
           "######.",
           "######C",
           "######.",
           "######C",
           "######.",
           "S..C..."),
          _REPEAT, REPEAT, "Aynı bloğu tekrar tekrar dizme; Tekrarla kullan.",
          (("repeat", 6, ["F"]), "L", ("repeat", 6, ["F"]))),
    Level(5, "Merdiven", "Döngüler", 2, 5, EAST,
          ("####E",
           "###C.",
           "##C.#",
           "#C.##",
           "SC###"),
          _REPEAT, None, "Basamaklardaki örüntüyü bul ve tekrarla.",
          (("repeat", 4, ["F", "L", "F", "R"]),)),
    Level(6, "Yan Cepler", "Döngüler", 3, 7, EAST,
          ("#########",
           "##C#C#C##",
           "S.......E",
           "#########"),
          _UNTIL, UNTIL, "Cebe gir, altını al, Geri Git ile çıkıp yola devam et.",
          (("until", ["F", "F", "L", "F", "B", "R"]),)),
    Level(7, "Sarmal", "Koşullar", 3, 5, NORTH,
          ("#C#######",
           "#.......C",
           "#.#####.#",
           "#.#####.#",
           "#.##E##.#",
           "#.##.##.#",
           "#.##.##.#",
           "#.#C....#",
           "#S#####C#"),
          _ALL, IF, "Her köşede bir altın: duvara değince geri çekil ve dön.",
          (("until", [("if", ["F"], ["B", "R"])]),)),
    Level(8, "Ters Sarmal", "Koşullar", 3, 6, NORTH,
          ("#######C#",
           "#######.#",
           "C.......#",
           "##.####.#",
           "##.####.#",
           "##.####.#",
           "##...E#.#",
           "##.####.#",
           "##C####S#"),
          _ALL, None, "Bu kez cepler iki kare derin ve yol sola kıvrılıyor.",
          (("until", [("if", ["F"], ["B", "B", "L"])]),)),
    Level(9, "Kıvrımlar", "Koşullar", 4, 8, NORTH,
          ("##E#####",
           "##.##C##",
           "#C....##",
           "#####.##",
           "#####.##",
           "#C###.##",
           "#.....C#",
           "#.######",
           "#S######"),
          _ALL, None, "Yol bazen sola, bazen sağa kıvrılır. Önce solu dene.",
          (("until", [("if", ["F"], ["B", "L", ("if", [], ["R", "R"])])]),)),
    Level(10, "Büyük Labirent", "Koşullar", 5, 8, EAST,
          (".#C......",
           ".###.###.",
           "...#.#E#.",
           "##.#.#.#.",
           "...#...#.",
           ".#####.#.",
           ".....#C#.",
           "####.###.",
           "S........"),
          _ALL, None, "Yolu tek tek dizebilir ya da sağ duvarı takip edebilirsin.",
          (_RIGHT_HAND,)),
)

COIN_COUNTS = {level.number: level.coin_count for level in LEVELS}


def coins_before(number: int) -> int:
    """Bu bölüme gelene kadar toplanabilecek en fazla altın."""
    return sum(count for n, count in COIN_COUNTS.items() if n < number)


def max_hints(level: Level) -> int:
    """Bölümdeki ipucu kademesi sayısı: o ana kadar toplanabilen altına göre artar."""
    wallet, k = coins_before(level.number), 0
    while (k + 1) * (k + 2) // 2 <= wallet:
        k += 1
    return min(k, count_blocks(build_program(list(level.solution))))


def hint_program(level: Level, step: int) -> list:
    """step. ipucuna kadar açılan çözüm parçası; son kademede çözümün tamamı."""
    full = build_program(list(level.solution))
    total, k = count_blocks(full), max_hints(level)
    return take(full, -(-total * step // k))[0]


_DONE = "“Çalıştır”a bas!"

# Her ipucu kademesi için: (ne yerleşti, sırada ne yapmalı)
HINT_NOTES = {
    2: (("Çözümün tamamı yerleşti: iki kare ilerle, sola dön, iki kare çık, sağa dön "
         "ve kapıya yürü.",
         "“Çalıştır”a bas. İleride de yolu parçalara böl: düz git, köşede dön."),),
    3: (("Üç kez Geri Git yerleşti: robot yüzünü çevirmeden koridorun sonuna kadar geriler.",
         "Robot hâlâ doğuya bakıyor ama kapı yukarıda. Yönünü yukarı çevir, sonra "
         "kapıya kaç kare kaldığını say."),
        ("Sola Dön ve iki İleri Git eklendi: robot yukarı dönüp kapıya çıkar.", _DONE)),
    4: (("Tekrarla içinde İleri Git yerleşti: robot alt koridorun sonuna kadar yürür.",
         "Köşede yukarı dönmen gerekecek. Sonra aynı uzunlukta bir koridor daha var."),
        ("Sola Dön ve ikinci bir Tekrarla eklendi.",
         "İkinci Tekrarla boş ama sayısı hazır. Üst koridorda ilerlemek için içine "
         "hangi blok girmeli?"),
        ("İkinci döngünün içi doldu: çözüm tamam.", _DONE)),
    5: (("Tekrarla 4 ve ilk İleri Git yerleşti: merdiven dört basamaktan oluşuyor.",
         "Tek bir basamağı düşün. Onu çıkaran hareketleri döngünün içine sırayla ekle; "
         "sonunda robot yine doğuya bakmalı."),
        ("Sola Dön ve İleri Git eklendi: robot artık basamağı çıkıyor.",
         "Basamağın sonunda robot yukarı bakıyor. Sonraki basamağa başlamadan yönünü "
         "düzeltmelisin."),
        ("Son dönüş eklendi: döngü basamağı dört kez çıkar.", _DONE)),
    6: (("“Çıkışa Ulaşana Kadar” ve ilk İleri Git yerleşti: yol aynı parçanın tekrarı.",
         "Tek parçayı düşün: cebin altına kaç adımda varırsın? Oraya gelince cebe dön."),
        ("Robot artık cebin altında durup yukarı bakıyor.",
         "Şimdi cebe girip altını al, sonra aynı yoldan geri çık."),
        ("Robot altını alıp koridora geri dönüyor.",
         "Robot hâlâ yukarı bakıyor. Döngü başa dönmeden yönünü koridora çevir."),
        ("Sağa Dön eklendi: tek parça tamam, döngü gerisini halleder.", _DONE)),
    7: (("“Çıkışa Ulaşana Kadar” yerleşti: içindekiler kapıya varana dek tekrarlanır.",
         "Her turda tek bir karar var: önün açık mı, kapalı mı? Bunun için koşul bloğu "
         "gerekecek."),
        ("İçine “Eğer Önü Açıksa / Değilse” geldi.",
         "Önce kolay tarafı doldur: önün açıksa robot ne yapmalı?"),
        ("Önü açıksa İleri Git: robot duvara kadar yürür ve cepteki altını alır.",
         "Sıra “Değilse” tarafında: robot cebin dibinde. Köşeye nasıl geri döner?"),
        ("“Değilse” içine Geri Git geldi: robot cepten köşeye çekilir.",
         "Köşede hâlâ aynı yöne bakıyor. Yolun devam ettiği tarafa dönmeli; bu sarmal "
         "hep aynı yöne kıvrılıyor."),
        ("Sağa Dön eklendi: çözüm tamam.", _DONE)),
    8: (("Döngü ve koşul yerleşti: robot her turda önüne bakıp karar verecek.",
         "Önceki sarmaldaki gibi önce “açıksa” tarafını doldur."),
        ("Önü açıksa İleri Git eklendi.",
         "Duvara değince robot cebin dibindedir. Bu cep daha derin: köşeye dönmek "
         "için kaç adım gerekir?"),
        ("“Değilse” içine bir Geri Git eklendi.",
         "Cep iki kare derin; tek geri adım köşeye yetmiyor."),
        ("İkinci Geri Git eklendi: robot artık köşeye dönüyor.",
         "Son iş yön: bu sarmal hangi tarafa kıvrılıyor? İlk köşeye haritada bak."),
        ("Sola Dön eklendi: çözüm tamam.", _DONE)),
    9: (("Döngü ve koşul yerleşti: robot her turda önüne bakacak.",
         "“Açıksa” tarafında robot yine yürümeli."),
        ("Önü açıksa İleri Git eklendi.",
         "Duvara değince cebin dibindesin. Önce köşeye geri çekil."),
        ("Geri Git eklendi: robot köşeye döner.",
         "Yol bazen solda, bazen sağda. Önce bir tarafa dön, sonra o tarafın açık "
         "olup olmadığını kontrol et."),
        ("Sola Dön ve ikinci bir koşul eklendi: robot önce solu dener.",
         "İç koşulun “açıksa” tarafı boş kalabilir. Yol yoksa robotun öbür tarafa "
         "bakması gerekir."),
        ("İç “Değilse” içine bir Sağa Dön geldi.",
         "Tek dönüş robotu yalnızca eski yönüne getirir; öbür tarafa bakması için bir "
         "şey daha gerek."),
        ("İkinci Sağa Dön eklendi: robot soldan sağa geçer. Çözüm tamam.", _DONE)),
    10: (("Döngü ve Sağa Dön yerleşti. Yöntemin adı “sağ duvarı takip et”: robot her "
          "turda önce sağa bakar.",
          "Sağa dönünce sor: önüm açık mı? Bunun için bir koşul gerekecek."),
         ("Koşul bloğu eklendi.", "Sağ taraf açıksa robot oraya yürümeli."),
         ("Önü açıksa İleri Git eklendi.",
          "Sağ kapalıysa sıradaki seçenek düz gitmek: eski yönüne dön ve yeniden "
          "kontrol et."),
         ("Sola Dön ve ikinci koşul eklendi: robot eski yönüne dönüp düz yola bakar.",
          "Düz yol açıksa robot yine yürümeli."),
         ("İç koşula İleri Git eklendi.",
          "Hem sağ hem ön kapalıysa geriye kalan seçenek sola bakmak."),
         ("Son Sola Dön eklendi: çözüm tamam.",
          "“Çalıştır”a bas. Yol uzun, istersen hızı 4× yap.")),
}


def shortest_path(maze: Maze) -> list:
    """Başlangıçtan çıkışa en kısa yolun kareleri."""
    came = {maze.start: None}
    queue = [maze.start]
    for x, y in queue:
        for cell in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if cell not in came and maze.is_open(*cell):
                came[cell] = (x, y)
                queue.append(cell)
    path, cell = [], maze.exit
    while cell:
        path.append(cell)
        cell = came[cell]
    return path


def verify() -> bool:

    all_ok = True
    for level in LEVELS:
        maze = level.maze()
        program = build_program(list(level.solution))
        won, steps = simulate(program, maze)
        used = count_blocks(program)
        on_path = maze.coins & set(shortest_path(maze))
        # 1-5: paralar yol üstünde; 6-10: yalnızca yan yollarda
        placed = on_path == maze.coins if level.number <= 5 else not on_path
        notes = len(HINT_NOTES.get(level.number, ())) == max_hints(level)
        ok = won and used <= level.par and placed and notes
        all_ok &= ok
        print(f"{level.number:>2}. {level.name:<15} {'OK ' if ok else 'HATA'} "
              f"para={level.coin_count} blok={used} hedef={level.par} adım={steps}")
    return all_ok


# ==========================================================================
# İLERLEME KAYDI
# ==========================================================================
# .exe olarak paketlenince __file__ geçici bir klasörü gösterir ve o klasör
# kapanışta silinir; bu durumda kayıt .exe dosyasının yanına yazılır.
SAVE_ANCHOR = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
DEFAULT_PATH = SAVE_ANCHOR.with_name("rota_kodu_ilerleme.json")


def hint_price(order: int) -> int:
    """Bir bölümdeki order. ipucunun bedeli: 1, 1, 2, 2, 3, 3..."""
    return (order + 1) // 2


class Progress:
    def __init__(self, path: Path = DEFAULT_PATH, unlock_all: bool = False):
        self.path = Path(path)
        self.unlock_all = unlock_all
        self.stars: dict[int, int] = {}
        self.seen: set[str] = set()      # gösterilmiş eğitim balonları
        self.hints: dict[int, int] = {}  # bölüm -> satın alınan ipucu sayısı
        self._load()
        # Deneme kipinde alınan ipuçları kayda yazılmaz.
        self._saved_hints = dict(self.hints)
        if unlock_all:
            self.hints = {}

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.stars = {int(k): max(0, min(3, int(v)))
                          for k, v in data.get("stars", {}).items()}
            self.seen = set(data.get("seen", []))
            self.hints = {int(k): max(0, int(v))
                          for k, v in data.get("hints", {}).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            # Dosya yoksa ya da bozuksa baştan başla.
            self.stars, self.seen, self.hints = {}, set(), {}

    def save(self) -> bool:
        data = {"stars": {str(k): v for k, v in sorted(self.stars.items())},
                "seen": sorted(self.seen),
                "hints": {str(k): v for k, v in sorted(
                    (self._saved_hints if self.unlock_all else self.hints).items())}}
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(temp, self.path)
            return True
        except OSError:
            return False

    def is_unlocked(self, number: int) -> bool:
        return self.unlock_all or number == 1 or (number - 1) in self.stars

    def complete(self, number: int, stars: int) -> bool:
        self.stars[number] = max(stars, self.stars.get(number, 0))
        return self.save()

    def balance(self, coin_counts: dict) -> int:
        """Cüzdan: bitirilen bölümlerin altınları eksi ipuçlarına ödenen.

        Her bölümün altını bir kez sayılır. Deneme kipinde hepsi kazanılmış kabul edilir.
        """
        earned = sum(count for number, count in coin_counts.items()
                     if self.unlock_all or number in self.stars)
        spent = sum(hint_price(i) for k in self.hints.values() for i in range(1, k + 1))
        return max(0, earned - spent)

    def buy_hint(self, number: int, limit: int, coin_counts: dict) -> bool:
        bought = self.hints.get(number, 0)
        if bought >= limit or self.balance(coin_counts) < hint_price(bought + 1):
            return False
        self.hints[number] = bought + 1
        self.save()
        return True

    def next_level(self, total: int) -> int:
        """Henüz bitirilmemiş ilk bölüm (hepsi bittiyse sonuncu)."""
        for number in range(1, total + 1):
            if number not in self.stars:
                return number
        return total

    @property
    def total_stars(self) -> int:
        return sum(self.stars.values())


# ==========================================================================
# RENKLER, ÖLÇEK VE GÖRSELLER
# ==========================================================================
# ----- renk paleti ---------------------------------------------------------
BG = "#150E22"
CARD = "#221733"
RAISED = "#32213F"
BORDER = "#6B4A34"
BORDER_HI = "#A9793A"
TEXT = "#F7ECD7"
MUTED = "#C4B09C"
INK = "#2A1014"
CYAN = "#22D3EE"
ACCENT = "#E0A84E"       # safran: arayüzün vurgu rengi
PINK = "#F472B6"
LIME = "#A3E635"
RED = "#FB7185"
GOLD = "#FBBF24"
DIFFICULTY_RED = "#EF4444"
BOARD_BG = "#0E1028"
WALL = "#1D3A86"
WALL_EDGE = "#1FA8A0"
FLOOR = "#2A1E37"

BLOCKS = {
    FORWARD: ("İleri Git", "#22D3EE"),
    BACK: ("Geri Git", "#60A5FA"),
    LEFT: ("Sola Dön", "#A78BFA"),
    RIGHT: ("Sağa Dön", "#F472B6"),
    REPEAT: ("Tekrarla", "#FBBF24"),
    UNTIL: ("Çıkışa Kadar", "#FB923C"),
    IF: ("Eğer / Değilse", "#34D399"),
}

FAMILY = "Segoe UI"
scale = 1.0
_cache: dict = {}


# ----- ölçek ve yazı -------------------------------------------------------
def px(value: float) -> int:
    return int(round(value * scale))


def ui_font(size: float, bold: bool = False) -> tuple:
    # Negatif boyut = piksel; DPI ölçeğini px() ile biz uyguluyoruz.
    return (FAMILY, -max(8, px(size)), "bold" if bold else "normal")


def prepare_windows():
    """Yüksek DPI desteği ve 60 FPS için hassas zamanlayıcı."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except (AttributeError, OSError):
        pass


def choose_scale(root) -> float:
    """Ekran DPI'ına göre ölçek; pencere ekrana sığacak şekilde sınırlanır."""
    global scale
    dpi = root.winfo_fpixels("1i") / 96.0
    fit = min(root.winfo_screenwidth() / 1280, root.winfo_screenheight() / 860)
    scale = max(0.85, min(dpi, fit))
    return scale


def title_font(size: float) -> tuple:
    return ("Georgia", -max(8, px(size)), "bold")


# ----- görseller -----------------------------------------------------------
def to_rgba(color: str, alpha: int = 255) -> tuple:
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16), alpha)


def mix_color(first: str, second: str, amount: float) -> str:
    a, b = to_rgba(first), to_rgba(second)
    return "#%02x%02x%02x" % tuple(
        int(round(a[i] + (b[i] - a[i]) * amount)) for i in range(3))


def clear_cache():
    _cache.clear()


def cached(key, maker):
    image = _cache.get(key)
    if image is None:
        image = _cache[key] = ImageTk.PhotoImage(maker())
    return image


def rounded_box(w: int, h: int, radius: int, fill: str | None, outline: str | None = None,
        width: int = 0, shadow: int = 0, glow: str | None = None,
        glow_size: int = 0, glow_alpha: int = 190):
    """Kenarları yumuşatılmış, isteğe bağlı gölgeli/parlamalı kutu.

    Görsel, kutunun merkezine yerleştirilmelidir (kenar payı simetriktir).
    """
    w, h = max(2, int(w)), max(2, int(h))
    key = ("box", w, h, radius, fill, outline, width, shadow, glow, glow_size, glow_alpha)

    def make():
        pad = max(shadow * 2, glow_size * 2, 2)
        size = (w + 2 * pad, h + 2 * pad)
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        r = min(radius, w // 2, h // 2)
        for color, blur, offset, alpha in (
                ("#000000" if shadow else None, shadow, shadow // 2, 120),
                (glow, glow_size, 0, glow_alpha)):
            if not color or not blur:
                continue
            layer = Image.new("RGBA", size, to_rgba(color, 0))
            ImageDraw.Draw(layer).rounded_rectangle(
                [pad, pad + offset, pad + w - 1, pad + offset + h - 1], r,
                fill=to_rgba(color, alpha))
            image.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur * 0.7)))
        ss = 4 if w * h < 40_000 else 2
        body = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
        ImageDraw.Draw(body).rounded_rectangle(
            [0, 0, w * ss - 1, h * ss - 1], r * ss,
            fill=to_rgba(fill) if fill else None,
            outline=to_rgba(outline) if outline else None, width=width * ss)
        body = body.resize((w, h), Image.LANCZOS)
        if not fill and glow:
            # İçi boş kutu: parlama yazının üstünü örtmesin.
            hole = Image.new("L", size, 255)
            ImageDraw.Draw(hole).rounded_rectangle(
                [pad, pad, pad + w - 1, pad + h - 1], r, fill=40)
            alpha = Image.composite(image.getchannel("A"),
                                    Image.new("L", size, 0), hole)
            image.putalpha(alpha)
        image.alpha_composite(body, (pad, pad))
        return image

    return cached(key, make)


def veil(w: int, h: int, alpha: int = 150):
    return cached(("veil", w, h, alpha),
                  lambda: Image.new("RGBA", (w, h), (5, 6, 14, alpha)))


def _arc(cx, cy, r, start, end, steps=10):
    return [(cx + r * math.cos(math.radians(start + (end - start) * i / steps)),
             cy + r * math.sin(math.radians(start + (end - start) * i / steps)))
            for i in range(steps + 1)]


def _icon_paths(name: str):
    """24x24 koordinatlarda (çizgiler, dolgular)."""
    if name == FORWARD:
        return [[(12, 20), (12, 4.5)], [(5, 11), (12, 4), (19, 11)]], []
    if name == BACK:
        return [[(12, 4), (12, 19.5)], [(5, 13), (12, 20), (19, 13)]], []
    if name in (LEFT, RIGHT):
        paths = [[(9, 3.5), (4, 8.5), (9, 13.5)],
                 [(4, 8.5), (13, 8.5)] + _arc(13, 15.5, 7, -90, 0) + [(20, 20.5)]]
        if name == RIGHT:
            paths = [[(24 - x, y) for x, y in path] for path in paths]
        return paths, []
    if name == REPEAT:
        return [[(4, 12), (4, 10)] + _arc(8, 10, 4, 180, 270) + [(19, 6)],
                [(16, 3), (19.5, 6), (16, 9)],
                [(20, 12), (20, 14)] + _arc(16, 14, 4, 0, 90) + [(5, 18)],
                [(8, 15), (4.5, 18), (8, 21)]], []
    if name == UNTIL:
        return [[(6, 21), (6, 4)]], [[(6, 4), (19, 4), (16, 8.5), (19, 13), (6, 13)]]
    if name == IF:
        return [[(12, 21), (12, 13), (5, 6)], [(12, 13), (19, 6)],
                [(5, 11), (5, 6), (10, 6)], [(14, 6), (19, 6), (19, 11)]], []
    if name == "play":
        return [], [[(7, 4), (20, 12), (7, 20)]]
    if name == "stop":
        return [], [[(6, 6), (18, 6), (18, 18), (6, 18)]]
    if name == "step":
        return [[(19, 5), (19, 19)]], [[(5, 5), (15, 12), (5, 19)]]
    if name == "reset":
        return [_arc(12, 12, 8, -60, 220, 24), [(15.5, 1.5), (16, 5.3), (11.8, 6)]], []
    if name == "help":
        return ([_arc(12, 9, 5, 180, 405, 20) + [(12, 14), (12, 15.5)],
                 [(12, 20), (12.2, 20)]], [])
    if name == "bulb":
        return ([_arc(12, 9.5, 6.5, 130, 410, 24) + [(14.5, 17), (9.5, 17), (7.8, 14.5)],
                 [(9.5, 20), (14.5, 20)], [(11, 22.5), (13, 22.5)]], [])
    if name == "clear":
        return [[(6, 6), (18, 18)], [(18, 6), (6, 18)]], []
    if name == "trash":
        return [[(3, 6), (21, 6)], [(9, 6), (9, 3), (15, 3), (15, 6)],
                [(5, 6), (6.5, 21), (17.5, 21), (19, 6)],
                [(10, 10), (10, 17)], [(14, 10), (14, 17)]], []
    if name == "back_arrow":
        return [[(15, 5), (8, 12), (15, 19)]], []
    if name == "next":
        return [[(9, 5), (16, 12), (9, 19)]], []
    if name == "home":
        return [[(3, 11), (12, 3), (21, 11)], [(5.5, 10), (5.5, 21), (18.5, 21), (18.5, 10)],
                [(10, 21), (10, 15), (14, 15), (14, 21)]], []
    if name == "grid":
        squares = [(4, 4), (14, 4), (4, 14), (14, 14)]
        return [], [[(x, y), (x + 6, y), (x + 6, y + 6), (x, y + 6)] for x, y in squares]
    if name == "lock":
        return ([_arc(12, 9, 4.5, 180, 360) + [(16.5, 11)], [(7.5, 9), (7.5, 11)]],
                [[(5, 11), (19, 11), (19, 21), (5, 21)]])
    if name == "door":
        return ([[(5, 22), (5, 9)] + _arc(12, 9, 7, 180, 360) + [(19, 22)],
                 [(2, 22), (22, 22)], [(15, 13.5), (15.2, 13.5)]], [])
    raise ValueError(name)


def icon_image(name: str, size: int, color: str):
    size = max(8, int(size))

    def make():
        ss = 4
        k = size * ss / 24
        image = Image.new("RGBA", (size * ss, size * ss), to_rgba(color, 0))
        draw = ImageDraw.Draw(image)
        width = max(1, int(2.4 * k))
        lines, fills = _icon_paths(name)
        for path in fills:
            points = [(x * k, y * k) for x, y in path]
            draw.polygon(points, fill=to_rgba(color))
        for path in lines:
            points = [(x * k, y * k) for x, y in path]
            draw.line(points, fill=to_rgba(color), width=width, joint="curve")
            for x, y in points:       # yuvarlak çizgi uçları
                draw.ellipse([x - width / 2, y - width / 2,
                              x + width / 2, y + width / 2], fill=to_rgba(color))
        return image.resize((size, size), Image.LANCZOS)

    return cached(("icon", name, size, color), make)


def star_image(size: int, filled: bool = True, glow: bool = False):
    size = max(6, int(size))

    def make():
        pad = size // 3 if glow else 2
        full = size + pad * 2
        ss = 4
        image = Image.new("RGBA", (full * ss, full * ss), to_rgba(GOLD, 0))
        draw = ImageDraw.Draw(image)
        center = full * ss / 2
        outer, inner = size * ss / 2, size * ss / 4.4
        points = []
        for i in range(10):
            radius = outer if i % 2 == 0 else inner
            angle = math.radians(-90 + i * 36)
            points.append((center + radius * math.cos(angle),
                           center + radius * math.sin(angle)))
        if glow:
            draw.polygon(points, fill=to_rgba(GOLD, 200))
            image = image.filter(ImageFilter.GaussianBlur(pad * ss / 3))
            draw = ImageDraw.Draw(image)
        if filled:
            draw.polygon(points, fill=to_rgba(GOLD))
        else:
            draw.polygon(points, fill=to_rgba(BORDER))
            draw.line(points + points[:2], fill=to_rgba(BORDER_HI), width=2 * ss, joint="curve")
        return image.resize((full, full), Image.LANCZOS)

    return cached(("star", size, filled, glow), make)


COIN_FRAMES = 16


def coin_image(size: int, frame: int = 0):
    """Kendi ekseninde dönen altın para."""
    size = max(8, int(size))
    frame %= COIN_FRAMES

    def make():
        ss = 4
        full = size * ss
        face = Image.new("RGBA", (full, full), to_rgba(GOLD, 0))
        draw = ImageDraw.Draw(face)
        draw.ellipse([0, 0, full - 1, full - 1], fill=to_rgba("#B7791F"))
        rim = full * 0.08
        draw.ellipse([rim, rim, full - rim, full - rim], fill=to_rgba(GOLD))
        inner = full * 0.22
        draw.ellipse([inner, inner, full - inner, full - inner],
                     outline=to_rgba("#B7791F"), width=max(1, int(full * 0.06)))
        draw.line([full * 0.5, full * 0.36, full * 0.5, full * 0.64],
                  fill=to_rgba("#B7791F"), width=max(1, int(full * 0.09)))
        draw.arc([rim * 2, rim * 2, full - rim * 2, full - rim * 2], 190, 260,
                 fill=to_rgba("#FFF6C2"), width=max(1, int(full * 0.07)))
        squash = max(0.18, abs(math.cos(frame / COIN_FRAMES * math.pi)))
        width = max(1, int(full * squash))
        image = Image.new("RGBA", (full, full), to_rgba(GOLD, 0))
        image.paste(face.resize((width, full), Image.LANCZOS), ((full - width) // 2, 0))
        return image.resize((size, size), Image.LANCZOS)

    return cached(("coin", size, frame), make)


# ==========================================================================
# ANADOLU MOTİFLERİ
# ==========================================================================
TERRA = "#A63D2F"
MADDER = "#5E1F2C"
TURQUOISE = "#1FA8A0"
SAFFRON = "#E0A84E"
CREAM = "#F3E3C3"
COBALT = "#1D3A86"
NIGHT = "#0E1028"


def _star8(draw, cx, cy, r, **style):
    """Selçuklu sekiz köşeli yıldızı (iki karenin birleşimi)."""
    inner = r * 0.765
    points = []
    for i in range(16):
        a = math.pi * i / 8
        d = r if i % 2 == 0 else inner
        points.append((cx + d * math.cos(a), cy + d * math.sin(a)))
    draw.polygon(points, **style)


def _diamond(draw, cx, cy, rx, ry, color):
    draw.polygon([(cx, cy - ry), (cx + rx, cy), (cx, cy + ry), (cx - rx, cy)], fill=color)


def menu_backdrop(w: int, h: int, glow_x: int):
    def make():
        top, bottom = to_rgba("#0C0F26"), to_rgba("#1E1026")
        ramp = Image.new("RGBA", (1, h))
        for y in range(h):
            k = y / max(1, h - 1)
            ramp.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3)) + (255,))
        image = ramp.resize((w, h))

        lattice = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(lattice)
        step = max(40, px(84))
        for row, y in enumerate(range(0, h + step, step)):
            for x in range(0, w + step, step):
                _star8(draw, x, y, step * 0.30, outline=to_rgba(SAFFRON, 22))
                _diamond(draw, x + step / 2, y + step / 2, step * 0.07, step * 0.07,
                         to_rgba(TURQUOISE, 34))
        image.alpha_composite(lattice)

        glow = Image.new("L", (w // 4, h // 4), 0)
        r = h * 0.11
        ImageDraw.Draw(glow).ellipse(
            [glow_x / 4 - r, h / 8 - r, glow_x / 4 + r, h / 8 + r], fill=70)
        glow = glow.filter(ImageFilter.GaussianBlur(r * 0.55)).resize((w, h))
        warm = Image.new("RGBA", (w, h), to_rgba("#C2622F"))
        warm.putalpha(glow)
        image.alpha_composite(warm)
        return image

    return cached(("backdrop", w, h, glow_x), make)


def kilim_band(w: int, h: int, flip: bool = False):
    def make():
        ss = 3
        W, H = w * ss, h * ss
        image = Image.new("RGBA", (W, H), to_rgba(MADDER))
        draw = ImageDraw.Draw(image)
        draw.rectangle([0, H * 0.16, W, H * 0.84], fill=to_rgba(TERRA))
        unit = H * 1.5
        count = int(W / unit) + 2
        start = (W - (count - 1) * unit) / 2
        for i in range(count):
            x = start + i * unit
            outer = (CREAM, SAFFRON)[i % 2]
            # basamaklı baklava (kilim göbeği)
            for level, color in ((1.0, outer), (0.66, COBALT), (0.34, TURQUOISE)):
                half = H * 0.31 * level
                for k, part in ((1.0, 0.34), (0.67, 0.67), (0.34, 1.0)):
                    draw.rectangle([x - half * k * 1.5, H / 2 - half * part,
                                    x + half * k * 1.5, H / 2 + half * part], fill=to_rgba(color))
            _diamond(draw, x + unit / 2, H / 2, H * 0.11, H * 0.17, to_rgba(SAFFRON))
        tooth = H * 0.32
        edge = H if not flip else 0
        sign = -1 if not flip else 1
        x = 0.0
        while x < W:
            draw.polygon([(x, edge), (x + tooth / 2, edge + sign * H * 0.14),
                          (x + tooth, edge)], fill=to_rgba(CREAM))
            x += tooth
        for y in (H * 0.14, H * 0.86):
            draw.line([(0, y), (W, y)], fill=to_rgba(SAFFRON), width=ss * 2)
        return image.resize((w, h), Image.LANCZOS)

    return cached(("kilim", w, h, flip), make)


def _arch_points(x0, y0, x1, y1, steps=40):
    """Sivri Osmanlı kemeri."""
    w = x1 - x0
    spring = y0 + w * 0.56
    mid = (x0 + x1) / 2
    left = []
    for i in range(steps + 1):
        t = i / steps
        ax, ay = x0, spring
        bx, by = x0, spring - w * 0.36
        cx, cy = mid - w * 0.17, y0 + w * 0.09
        dx, dy = mid, y0
        u = 1 - t
        left.append((u**3 * ax + 3*u*u*t * bx + 3*u*t*t * cx + t**3 * dx,
                     u**3 * ay + 3*u*u*t * by + 3*u*t*t * cy + t**3 * dy))
    right = [(x0 + x1 - x, y) for x, y in reversed(left[:-1])]
    return [(x0, y1)] + left + right + [(x1, y1)]


def arch_niche(w: int, h: int):
    def make():
        ss = 3
        W, H = w * ss, h * ss
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        m = W * 0.015
        draw.polygon(_arch_points(m, m, W - m, H - m), fill=to_rgba(SAFFRON))
        m2 = W * 0.035
        draw.polygon(_arch_points(m2, m2, W - m2, H - m2), fill=to_rgba(COBALT))

        # çini kuşağı
        tiles = Image.new("RGBA", (W, H), to_rgba(COBALT))
        pen = ImageDraw.Draw(tiles)
        step = W / 10
        for row in range(int(H / step) + 2):
            for col in range(11):
                x, y = col * step, row * step
                _star8(pen, x, y, step * 0.36, fill=to_rgba(TURQUOISE))
                _star8(pen, x, y, step * 0.17, fill=to_rgba(CREAM))
                _diamond(pen, x + step / 2, y + step / 2, step * 0.14, step * 0.14, to_rgba(TERRA))
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).polygon(_arch_points(m2, m2, W - m2, H - m2), fill=255)
        image.paste(tiles, (0, 0), mask)

        m3 = W * 0.13
        draw.polygon(_arch_points(m3, m3, W - m3, H - m3 * 0.75), fill=to_rgba(SAFFRON))
        m4 = W * 0.148
        draw.polygon(_arch_points(m4, m4, W - m4, H - m4 * 0.72), fill=to_rgba(NIGHT))
        _star8(draw, W / 2, H * 0.43, W * 0.27, outline=to_rgba(SAFFRON, 60), width=ss * 2)
        return image.resize((w, h), Image.LANCZOS)

    return cached(("arch", w, h), make)


def lantern(size: int):
    """Pirinç fener; zinciri ayrı çizilir. Görselin merkezi camın ortasıdır."""
    def make():
        ss = 4
        S = size * ss
        image = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        glow = Image.new("RGBA", (S, S), to_rgba("#FFB547", 0))
        ImageDraw.Draw(glow).ellipse([S * .24, S * .24, S * .76, S * .76],
                                     fill=to_rgba("#FFB547", 150))
        image.alpha_composite(glow.filter(ImageFilter.GaussianBlur(S * 0.09)))
        draw = ImageDraw.Draw(image)

        def poly(points, color):
            draw.polygon([(x * S, y * S) for x, y in points], fill=to_rgba(color))

        draw.ellipse([S * .47, S * .15, S * .53, S * .22], outline=to_rgba(SAFFRON), width=ss * 2)
        poly([(.5, .21), (.62, .32), (.38, .32)], SAFFRON)
        poly([(.38, .32), (.62, .32), (.68, .50), (.59, .68), (.41, .68), (.32, .50)], SAFFRON)
        poly([(.40, .345), (.485, .345), (.485, .655), (.425, .655), (.35, .50)], "#FFD98A")
        poly([(.515, .345), (.60, .345), (.65, .50), (.575, .655), (.515, .655)], "#FF9F43")
        _diamond(draw, S * .5, S * .50, S * .05, S * .09, to_rgba(TERRA))
        poly([(.41, .68), (.59, .68), (.55, .74), (.45, .74)], SAFFRON)
        poly([(.47, .74), (.53, .74), (.5, .84)], TURQUOISE)
        return image.resize((size, size), Image.LANCZOS)

    return cached(("lantern", size), make)


def divider(w: int, h: int):
    def make():
        ss = 3
        W, H = w * ss, h * ss
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle([0, H * .45, W * .40, H * .55], fill=to_rgba(SAFFRON))
        draw.rectangle([W * .60, H * .45, W, H * .55], fill=to_rgba(SAFFRON))
        for x, r, color in ((.44, .28, TURQUOISE), (.50, .48, TERRA), (.56, .28, TURQUOISE)):
            _diamond(draw, W * x, H / 2, H * r, H * r, to_rgba(color))
        _diamond(draw, W * .5, H / 2, H * .18, H * .18, to_rgba(CREAM))
        return image.resize((w, h), Image.LANCZOS)

    return cached(("divider", w, h), make)


# ==========================================================================
# ROBOT ÇİZİMİ
# ==========================================================================
ANGLE_STEP = 5      # derece; dönüş animasyonu için önbellek adımı


def _top_view(size: int) -> Image.Image:
    """Üstten görünüm, kuzeye (yukarı) bakan robot. 46x46 koordinat."""
    k = size / 46
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def rect(x, y, w, h, r, color):
        draw.rounded_rectangle([x * k, y * k, (x + w) * k, (y + h) * k], r * k,
                               fill=to_rgba(color))

    rect(3, 15, 8, 24, 3.5, "#6B73B8")          # paletler
    rect(35, 15, 8, 24, 3.5, "#6B73B8")
    rect(8, 9, 30, 33, 11, "#E8ECFF")           # gövde
    rect(12, 12, 22, 11, 5.5, INK)            # vizör
    for x in (18, 28):                          # gözler
        draw.ellipse([(x - 2.8) * k, 14.7 * k, (x + 2.8) * k, 20.3 * k], fill=to_rgba(CYAN))
    draw.polygon([(23 * k, 1 * k), (30 * k, 8 * k), (16 * k, 8 * k)], fill=to_rgba(CYAN))
    draw.ellipse([19 * k, 28 * k, 27 * k, 36 * k], fill=to_rgba(LIME))
    return image


class RobotSprite:
    def __init__(self, size: int):
        self.size = max(12, int(size))
        self._base = None

    def frame(self, angle: float):
        step = int(round(angle / ANGLE_STEP)) * ANGLE_STEP % 360

        def make():
            if self._base is None:
                self._base = _top_view(self.size * 4)
            rotated = self._base.rotate(-step, resample=Image.BICUBIC)
            return rotated.resize((self.size, self.size), Image.LANCZOS)

        return cached(("robot", self.size, step), make)


def mascot(size: int, frame: int, blink: bool = False, frames: int = 16):
    """Ana menüdeki el sallayan sevimli robot. 120x120 koordinat."""
    size = int(size)

    def make():
        ss = 3
        k = size * ss / 120
        image = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        white, shade, limb = "#F4F6FF", "#C9D0F5", "#8F98E0"

        def box(x0, y0, x1, y1):
            return [x0 * k, y0 * k, x1 * k, y1 * k]

        def rect(x0, y0, x1, y1, r, color):
            draw.rounded_rectangle(box(x0, y0, x1, y1), r * k, fill=to_rgba(color))

        def oval(x, y, rx, ry, color):
            draw.ellipse(box(x - rx, y - ry, x + rx, y + ry), fill=to_rgba(color))

        def line(points, color, width):
            draw.line([(x * k, y * k) for x, y in points], fill=to_rgba(color),
                      width=max(1, int(width * k)), joint="curve")
            for x, y in (points[0], points[-1]):     # yuvarlak uçlar
                oval(x, y, width / 2, width / 2, color)

        wave = math.sin(frame / frames * math.tau)
        hand = (108 + 4 * wave, 71 + 2.5 * abs(wave))

        # ayaklar ve kollar (gövdenin arkasında)
        oval(49, 111, 10, 6, limb)
        oval(71, 111, 10, 6, limb)
        line([(45, 88), (33, 94), (30, 99)], limb, 7)
        oval(29.5, 100, 6, 6, white)
        line([(75, 89), (95, 91), hand], limb, 7)
        oval(hand[0], hand[1], 7.5, 7.5, white)
        oval(hand[0] - 6 + wave, hand[1] + 1.5, 3, 3, white)      # başparmak

        # gövde
        rect(39, 74, 81, 110, 18, shade)
        rect(39, 74, 81, 105, 17, white)
        oval(60, 91, 7.5, 7.5, shade)                               # göğüs ışığı
        oval(60, 91, 5, 5, LIME)
        oval(58.3, 89.3, 1.6, 1.6, "#FFFFFF")

        # anten
        line([(60, 22), (60, 13)], limb, 3)
        oval(60, 10, 6.5, 6.5, GOLD)
        oval(58, 8, 2, 2, "#FFF6C2")

        # kulaklıklar ve baş
        for x in (19, 101):
            oval(x, 49, 8, 11, CYAN)
            oval(x, 49, 4, 6, "#0E7F94")
        rect(19, 19, 101, 81, 30, shade)
        rect(19, 19, 101, 76, 29, white)
        rect(36, 23, 62, 27, 2, "#FFFFFF")                          # parlama

        # yüz ekranı
        rect(28, 31, 92, 70, 19, INK)
        for x in (46, 74):
            if blink:            # mutlu kapalı göz
                line([(x - 7, 50), (x - 3.5, 46), (x, 45), (x + 3.5, 46), (x + 7, 50)],
                     CYAN, 3.2)
            else:
                oval(x, 47.5, 8.2, 9.8, CYAN)
                oval(x, 49, 5.2, 6.4, "#0B5563")
                oval(x + 2.8, 43.5, 3.1, 3.1, "#FFFFFF")
                oval(x - 2.6, 52, 1.5, 1.5, "#FFFFFF")
        for x in (36, 84):                                          # yanaklar
            oval(x, 60.5, 4.2, 2.2, "#1C6C80")
        draw.chord(box(53, 52, 67, 66), 20, 160, fill=to_rgba("#8BEFFC"))   # gülümseme
        return image.resize((size, size), Image.LANCZOS)

    return cached(("mascot", size, frame, blink), make)


# ==========================================================================
# ANİMASYONLAR
# ==========================================================================
FRAME = 1 / 60


def linear(p):
    return p


def ease_in_out(p):
    return 4 * p * p * p if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def ease_out(p):
    return 1 - (1 - p) ** 3


def ease_out_back(p):
    c = 1.9
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


class Tween:
    def __init__(self, duration, update, done, ease, tag, delay):
        self.duration = max(0.001, duration)
        self.update, self.done, self.ease, self.tag = update, done, ease, tag
        self.elapsed = -delay
        self.dead = False


class Animator:
    def __init__(self, root):
        self.root = root
        self.tweens: list[Tween] = []
        self.tickers: dict = {}          # ad -> (işlev, etiket)
        self.time = 0.0
        self.fps = 60.0
        self._last = time.perf_counter()
        self._loop()

    def tween(self, duration, update=None, done=None, ease=ease_in_out,
              tag="ui", delay=0.0) -> Tween:
        tween = Tween(duration, update, done, ease, tag, delay)
        self.tweens.append(tween)
        return tween

    def add_ticker(self, name, function, tag="ui"):
        self.tickers[name] = (function, tag)

    def remove_ticker(self, name):
        self.tickers.pop(name, None)

    def cancel(self, tag):
        """Etiketli animasyonları 'done' çağırmadan durdurur."""
        for tween in self.tweens:
            if tween.tag == tag:
                tween.dead = True
        for name in [n for n, (_, t) in self.tickers.items() if t == tag]:
            del self.tickers[name]

    def _loop(self):
        start = time.perf_counter()
        dt = min(start - self._last, 0.05)
        self._last = start
        self.time += dt
        if dt > 0:
            self.fps += (1 / dt - self.fps) * 0.05
        try:
            self._advance(dt)
        except Exception:                 # tek bir hata döngüyü durdurmasın
            traceback.print_exc()
        finally:
            wait = FRAME - (time.perf_counter() - start)
            self.root.after(max(1, int(wait * 1000)), self._loop)

    def _advance(self, dt):
        for tween in list(self.tweens):
            if tween.dead:
                continue
            tween.elapsed += dt
            if tween.elapsed < 0:
                continue
            progress = min(1.0, tween.elapsed / tween.duration)
            if tween.update:
                tween.update(tween.ease(progress))
            if progress >= 1 and not tween.dead:
                tween.dead = True
                if tween.done:
                    tween.done()
        self.tweens = [t for t in self.tweens if not t.dead]
        for function, _ in list(self.tickers.values()):
            function(dt, self.time)


class Particles:
    """Kıvılcım ve konfeti. Yalnızca kendi öğelerini günceller."""

    def __init__(self, canvas, animator):
        self.canvas = canvas
        self.animator = animator
        self.items: list[dict] = []

    def _start(self):
        self.animator.add_ticker("particles", self._tick, tag="particles")

    def clear(self):
        self.items = []
        self.canvas.delete("particle")
        self.animator.remove_ticker("particles")

    def sparks(self, x, y, dx, dy, count=22):
        for _ in range(count):
            angle = math.atan2(-dy, -dx) + random.uniform(-1.3, 1.3)
            speed = random.uniform(120, 340) * scale
            color = random.choice((GOLD, "#FFF3B0", "#FB923C", TEXT))
            item = self.canvas.create_line(x, y, x, y, fill=color,
                                           width=max(1, px(2)), tags="particle")
            self.items.append(dict(item=item, kind="spark", x=x, y=y,
                                   vx=math.cos(angle) * speed, vy=math.sin(angle) * speed,
                                   life=random.uniform(0.25, 0.55), gravity=500 * scale))
        self._start()

    def confetti(self, width, height, count=120):
        colors = (CYAN, PINK, GOLD, LIME, "#A78BFA", "#60A5FA")
        for _ in range(count):
            x = random.uniform(0, width)
            y = random.uniform(-height * 0.6, -10)
            size = random.uniform(5, 10) * scale
            item = self.canvas.create_polygon(0, 0, 0, 0, 0, 0, fill=random.choice(colors),
                                              outline="", tags="particle")
            self.items.append(dict(item=item, kind="confetti", x=x, y=y, size=size,
                                   vx=random.uniform(-40, 40) * scale,
                                   vy=random.uniform(140, 280) * scale,
                                   spin=random.uniform(-7, 7), angle=random.uniform(0, 6),
                                   life=random.uniform(3.5, 5.5), limit=height + 20))
        self._start()

    def _tick(self, dt, _time):
        alive = []
        for p in self.items:
            p["life"] -= dt
            p["x"] += p["vx"] * dt
            p["y"] += p["vy"] * dt
            if p["life"] <= 0 or p["y"] > p.get("limit", 10 ** 6):
                self.canvas.delete(p["item"])
                continue
            if p["kind"] == "spark":
                p["vy"] += p["gravity"] * dt
                self.canvas.coords(p["item"], p["x"], p["y"],
                                   p["x"] - p["vx"] * 0.025, p["y"] - p["vy"] * 0.025)
            else:
                p["angle"] += p["spin"] * dt
                c, s = math.cos(p["angle"]), math.sin(p["angle"])
                w, h = p["size"], p["size"] * 0.5 * abs(math.cos(p["angle"] * 1.7)) + 1
                points = []
                for ox, oy in ((-w, -h), (w, -h), (w, h), (-w, h)):
                    points += [p["x"] + (ox * c - oy * s) * 0.6,
                               p["y"] + (ox * s + oy * c) * 0.6]
                self.canvas.coords(p["item"], *points)
            alive.append(p)
        self.items = alive
        if not alive:
            self.animator.remove_ticker("particles")


# ==========================================================================
# LABİRENT ÇİZİMİ
# ==========================================================================
PULSE_FRAMES = 12


class Board:
    def __init__(self, canvas, animator, particles, level):
        self.canvas = canvas
        self.anim = animator
        self.particles = particles
        self.level = level
        self.maze = level.maze()
        self.cell = 0
        self.origin = (0, 0)
        self.robot_item = None
        self.exit_item = None
        self.door_item = None
        self.coin_items: dict = {}
        self.coin_frame = 0
        self.sprite = None
        self._reset_state()

    def _reset_state(self):
        self.x, self.y = map(float, self.maze.start)
        self.angle = self.maze.heading * 90.0
        self.trail: list[tuple] = []
        self.lunge = (0.0, 0.0)
        self.shake = (0, 0)
        self.bob = 0
        self.coins_left = set(self.maze.coins)

    # ----- çizim -----------------------------------------------------------
    def draw(self, x, y, width, height):
        maze = self.maze
        pad = px(8)
        self.cell = int(min((width - 2 * pad) / maze.cols, (height - 2 * pad) / maze.rows,
                            px(92)))
        board_w, board_h = self.cell * maze.cols, self.cell * maze.rows
        ox = int(x + (width - board_w) / 2)
        oy = int(y + (height - board_h) / 2)
        self.origin = (ox, oy)
        self.shake = (0, 0)
        c = self.canvas
        c.create_image(ox + board_w / 2, oy + board_h / 2, tags="board",
                       image=rounded_box(board_w + 2 * pad, board_h + 2 * pad, px(14), BOARD_BG))
        gap = max(2, self.cell // 16)
        side, radius = self.cell - gap, max(4, self.cell // 6)
        wall = rounded_box(side, side, radius, WALL, outline=WALL_EDGE, width=1)
        floor = rounded_box(side, side, radius, FLOOR)
        for row in range(maze.rows):
            for col in range(maze.cols):
                image = floor if maze.is_open(col, row) else wall
                c.create_image(*self._center(col, row), image=image, tags="board")

        ex, ey = self._center(*maze.exit)
        self.exit_item = c.create_image(ex, ey, image=self._exit_image(0), tags="board")
        self.door_item = c.create_image(ex, ey, tags="board")
        self._show_door()

        for cell in self.trail:
            self._draw_dot(cell)
        self._draw_coins()
        self.sprite = RobotSprite(int(self.cell * 0.82))
        self.robot_item = c.create_image(0, 0, tags=("board", "robot"))
        self.sync()

    @property
    def locked(self) -> bool:
        return bool(self.coins_left)

    def _show_door(self):
        name, color = ("lock", GOLD) if self.locked else ("door", LIME)
        self.canvas.itemconfigure(self.door_item,
                                  image=icon_image(name, int(self.cell * 0.6), color))
        self.canvas.itemconfigure(self.exit_item, image=self._exit_image(0))

    def _draw_coins(self):
        self.canvas.delete("coin")
        self.coin_items = {}
        image = coin_image(int(self.cell * 0.46), self.coin_frame)
        for cell in self.coins_left:
            x, y = self._center(*cell)
            self.coin_items[cell] = self.canvas.create_image(
                x + self.shake[0], y + self.shake[1], image=image, tags=("board", "coin"))
        self.canvas.tag_raise("robot")

    def set_coins(self, left):
        """Ekrandaki paraları yorumlayıcının durumuyla eşitler."""
        self.anim.cancel("coin")
        self.canvas.delete("coinfx")
        self.coins_left = set(left)
        self._draw_coins()
        self._show_door()
        self.canvas.tag_raise("overlay")

    def collect(self, cell):
        """Parayı alır: yukarı süzülüp küçülür; son paraysa kapı açılır."""
        item = self.coin_items.pop(cell, None)
        self.coins_left.discard(cell)
        if item is None:
            return
        x, y = self._center(*cell)
        self.canvas.dtag(item, "coin")
        self.canvas.addtag_withtag("coinfx", item)
        self.canvas.tag_raise(item)
        self.canvas.tag_raise("overlay")
        size = self.cell * 0.46

        def update(p):
            self.canvas.coords(item, x, y - self.cell * 0.55 * p)
            step = int(size * (1.25 - 0.8 * p) / 3) * 3
            self.canvas.itemconfigure(item, image=coin_image(step, int(p * 24)))

        self.anim.tween(0.45, update, lambda: self.canvas.delete(item), tag="coin")
        self.particles.sparks(x, y, 0, 1, count=10)
        self.canvas.tag_raise("particle")
        if not self.coins_left:
            self._show_door()
            ex, ey = self._center(*self.maze.exit)
            self.particles.sparks(ex, ey, 0, 1, count=26)
            self.canvas.tag_raise("particle")

    def _exit_image(self, index):
        if self.locked:
            side = self.cell - max(2, self.cell // 16)
            return rounded_box(side, side, max(4, self.cell // 6), "#2A2418",
                         outline="#8A6D1D", width=2)
        wave = 0.5 - 0.5 * math.cos(index / PULSE_FRAMES * math.tau)
        side = self.cell - max(2, self.cell // 16)
        return rounded_box(side, side, max(4, self.cell // 6), "#1C2A1E", outline=LIME, width=2,
                     glow=LIME, glow_size=max(4, self.cell // 7),
                     glow_alpha=int(80 + 170 * wave))

    def _center(self, col, row):
        ox, oy = self.origin
        return ox + (col + 0.5) * self.cell, oy + (row + 0.5) * self.cell

    def _draw_dot(self, cell):
        size = max(6, self.cell // 6)
        x, y = self._center(*cell)
        x, y = x + self.shake[0], y + self.shake[1]
        image = rounded_box(size, size, size // 2, mix_color(FLOOR, ACCENT, 0.75),
                      glow=ACCENT, glow_size=max(3, size // 2), glow_alpha=150)
        self.canvas.create_image(x, y, image=image, tags=("board", "trail"))

    def sync(self):
        """Yalnızca robotun konumunu ve karesini günceller."""
        if not self.robot_item:
            return
        x, y = self._center(self.x + self.lunge[0], self.y + self.lunge[1])
        self.canvas.coords(self.robot_item, x + self.shake[0], y + self.shake[1] + self.bob)
        self.canvas.itemconfigure(self.robot_item, image=self.sprite.frame(self.angle))

    def tick(self, _dt, now):
        """Bekleme hareketi ve çıkışın nabız gibi parlaması."""
        if not self.robot_item:
            return
        bob = round(math.sin(now * 2.6) * max(1, self.cell * 0.025))
        if bob != self.bob:
            self.bob = bob
            self.sync()
        index = int(now * 9) % PULSE_FRAMES
        self.canvas.itemconfigure(self.exit_item, image=self._exit_image(index))
        frame = int(now * 11) % COIN_FRAMES
        if frame != self.coin_frame:
            self.coin_frame = frame
            image = coin_image(int(self.cell * 0.46), frame)
            for item in self.coin_items.values():
                self.canvas.itemconfigure(item, image=image)

    # ----- durum -----------------------------------------------------------
    def reset(self):
        self._set_shake(0, 0)
        self._reset_state()
        self.canvas.delete("trail")
        self.set_coins(self.maze.coins)
        self.sync()

    def snap(self, col, row, heading):
        self._set_shake(0, 0)
        self.x, self.y, self.angle = float(col), float(row), heading * 90.0
        self.lunge = (0.0, 0.0)
        self.sync()

    def _set_shake(self, sx, sy):
        sx, sy = int(sx), int(sy)
        dx, dy = sx - self.shake[0], sy - self.shake[1]
        if dx or dy:
            self.canvas.move("board", dx, dy)
            self.shake = (sx, sy)

    # ----- animasyonlar ----------------------------------------------------
    def move_to(self, col, row, duration, done):
        from_x, from_y = self.x, self.y
        cell = (int(round(from_x)), int(round(from_y)))
        if cell not in self.trail:
            self.trail.append(cell)
            self._draw_dot(cell)
            self.canvas.tag_raise("robot")
            self.canvas.tag_raise("overlay")

        def update(p):
            self.x = from_x + (col - from_x) * p
            self.y = from_y + (row - from_y) * p
            self.sync()

        self.anim.tween(duration, update, done, ease_in_out, tag="step")

    def turn(self, direction, duration, done):
        start = self.angle

        def update(p):
            self.angle = start + 90 * direction * p
            self.sync()

        self.anim.tween(duration, update, done, ease_in_out, tag="step")

    def bump(self, delta, duration, done):
        dx, dy = delta
        hit = [False]

        def update(p):
            reach = math.sin(math.pi * min(1.0, p / 0.45)) * 0.3
            self.lunge = (dx * reach, dy * reach)
            if p >= 0.22:
                if not hit[0]:
                    hit[0] = True
                    x, y = self._center(self.x + dx * 0.5, self.y + dy * 0.5)
                    self.particles.sparks(x, y, dx, dy)
                    self.canvas.tag_raise("particle")
                fade = (1 - p) * px(9)
                self._set_shake(math.sin(p * 55) * fade, math.cos(p * 47) * fade * 0.5)
            self.sync()

        def finish():
            self.lunge = (0.0, 0.0)
            self._set_shake(0, 0)
            self.sync()
            done()

        self.anim.tween(duration, update, finish, linear, tag="step")


# ==========================================================================
# PALET VE SÜRÜKLE-BIRAK
# ==========================================================================
MAX_BLOCKS = 24


def _inside(rect, x, y):
    return rect is not None and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _center(rect):
    return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2


class Metrics:
    """Blok ölçüleri. k < 1 ise uzun programlar sığsın diye sıkıştırılır."""

    def __init__(self, k=1.0):
        self.k = k
        self.row = px(40 * k)
        self.gap = px(6 * k)
        self.header = px(40 * k)
        self.else_h = px(30 * k)
        self.pad = px(7 * k)
        self.foot = px(8 * k)
        self.empty = px(34 * k)
        self.indent = px(14)
        self.radius = px(10 * k)
        self.font = max(10, 14 * k)
        self.icon = px(18 * k)

    def block_height(self, block):
        if not block.is_container:
            return self.row
        height = self.header + self.slot_height(block.body) + self.foot
        if block.kind == IF:
            height += self.else_h + self.slot_height(block.orelse)
        return height

    def slot_height(self, items):
        if not items:
            return self.empty + 2 * self.pad
        return (sum(self.block_height(b) for b in items)
                + self.gap * (len(items) - 1) + 2 * self.pad)


class Workspace:
    def __init__(self, canvas, animator, program, kinds, on_change, on_message):
        self.canvas = canvas
        self.anim = animator
        self.program = program
        self.kinds = kinds
        self.on_change = on_change
        self.on_message = on_message
        self.locked = False
        self.active = None              # çalışan blok
        self.pending = None             # basıldı ama henüz sürüklenmiyor
        self.drag = None
        self.settling = False
        self.palette_area = self.area = self.drop_area = self.trash_area = None
        self.trash_hot = False
        self.metrics = Metrics()
        self._clear_drag()

    def _clear_drag(self):
        self.pending = self.drag = None
        self.ghost = None               # (liste, sıra): bırakma önizlemesi
        self.ghost_h = 0
        self.hidden = None              # yerine otururken gizlenen blok
        self.settling = False
        self.fixed_k = None

    def cancel_drag(self):
        self.anim.cancel("ws")
        if self.drag and self.drag["origin"]:
            items, index = self.drag["origin"]
            items.insert(index, self.drag["block"])
        self.canvas.delete("drag")
        self._clear_drag()

    # ----- yerleşim ve çizim -----------------------------------------------
    def draw(self, palette_card, program_card):
        x, y, w, h = palette_card
        self.palette_area = (x, y, x + w, y + h)
        x, y, w, h = program_card
        pad = px(14)
        trash_h = px(52)
        self.area = (x + pad, y + px(46), x + w - pad, y + h - trash_h - pad - px(8))
        self.drop_area = (x, y, x + w, self.area[3] + px(6))
        self.trash_area = (x + pad, y + h - trash_h - pad, x + w - pad, y + h - pad)
        self.count_pos = (x + w - px(16), y + px(24))
        self.canvas.create_text(x + px(16), y + px(24), anchor="w", text="Programın",
                                fill=TEXT, font=ui_font(15, True))
        self.count_item = self.canvas.create_text(*self.count_pos, anchor="e", fill=MUTED,
                                                  font=ui_font(13))
        self._draw_palette()
        self.draw_trash()
        self.draw_program()

    def _draw_palette(self):
        c = self.canvas
        x0, y0, x1, y1 = self.palette_area
        c.create_text(x0 + px(16), y0 + px(24), anchor="w", text="Bloklar",
                      fill=TEXT, font=ui_font(15, True))
        self.palette_rects = []
        top = y0 + px(46)
        for kind in self.kinds:
            rect = (x0 + px(14), top, x1 - px(14), top + px(40))
            label = BLOCKS[kind][0] + (" (N)" if kind == REPEAT else "")
            self._chip(rect, kind, label, Metrics(), "palette")
            self.palette_rects.append((rect, kind))
            top += px(48)
        c.create_text(x0 + px(16), y1 - px(118), anchor="sw", fill=MUTED,
                      width=x1 - x0 - px(28), font=ui_font(12),
                      text="Sürükle ya da tıkla.\nSağ tık bloğu siler.")

    def palette_rect_of(self, kind):
        for rect, item in self.palette_rects:
            if item == kind:
                return rect
        return None

    def _chip(self, rect, kind, label, m, tag, shadow=3):
        c = self.canvas
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        cx, cy = _center(rect)
        c.create_image(cx, cy, tags=tag, image=rounded_box(w, h, m.radius, BLOCKS[kind][1],
                                                     shadow=px(shadow)))
        c.create_image(rect[0] + px(20), cy, tags=tag, image=icon_image(kind, m.icon, INK))
        c.create_text(rect[0] + px(36), cy, anchor="w", tags=tag, text=label,
                      fill=INK, font=ui_font(m.font, True))

    def draw_trash(self, hot=False):
        c = self.canvas
        c.delete("trash")
        self.trash_hot = hot
        if not self.trash_area:
            return
        x0, y0, x1, y1 = self.trash_area
        color = RED if hot else "#7A4668"
        c.create_rectangle(x0, y0, x1, y1, outline=color, width=px(2 if hot else 1),
                           dash=(6, 4), fill=mix_color(CARD, RED, 0.2) if hot else "",
                           tags="trash")
        cx, cy = _center(self.trash_area)
        text = "Bırak ve sil" if hot else "Silmek için buraya sürükle"
        item = c.create_text(cx + px(14), cy, text=text, fill="#FDA4AF",
                             font=ui_font(13), tags="trash")
        left = c.bbox(item)[0]
        c.create_image(left - px(18), cy, image=icon_image("trash", px(20), "#FDA4AF"),
                       tags="trash")

    def draw_program(self):
        c = self.canvas
        c.delete("prog")
        c.delete("hl")
        if not self.area:
            return
        self.block_hits, self.count_hits, self.slots, self.block_rects = [], [], [], {}
        x0, y0, x1, y1 = self.area
        k = self.fixed_k
        if k is None:
            k = self._fit_scale(0)
        self.metrics = Metrics(k)
        self._draw_list(self.program, x0, y0, x1 - x0, 0, self.drop_area)
        used = count_blocks(self.program)
        c.itemconfigure(self.count_item, text=f"{used} blok")
        self._draw_highlight()
        c.tag_raise("overlay")
        c.tag_raise("drag")

    def _fit_scale(self, extra):
        natural = Metrics()
        needed = natural.slot_height(self.program) + extra
        available = self.area[3] - self.area[1]
        if needed <= available:
            return 1.0
        return max(0.34, available / needed * 0.95)

    def _entries(self, items):
        entries = [b for b in items]
        if self.ghost and self.ghost[0] is items:
            entries.insert(self.ghost[1], None)
        return entries

    def _draw_list(self, items, x, y, width, depth, slot_rect):
        """Listeyi çizer; kapladığı yüksekliği döndürür."""
        c, m = self.canvas, self.metrics
        mids, cursor = [], y
        entries = self._entries(items)
        if not entries:
            text = "Blokları buraya sürükle" if depth == 0 else "buraya bırak"
            c.create_rectangle(x, cursor, x + width, cursor + m.empty, outline=BORDER_HI,
                               dash=(5, 4), tags="prog")
            c.create_text(x + width / 2, cursor + m.empty / 2, text=text, fill=MUTED,
                          font=ui_font(m.font - 1), tags="prog")
            cursor += m.empty + m.gap
        for block in entries:
            if block is None:
                height = max(m.row, int(self.ghost_h * m.k))
                c.create_image(x + width / 2, cursor + height / 2, tags="prog",
                               image=rounded_box(width, height, m.radius, mix_color(CARD, ACCENT, 0.18)))
                c.create_rectangle(x + 2, cursor + 2, x + width - 2, cursor + height - 2,
                                   outline=ACCENT, width=px(2), dash=(6, 4), tags="prog")
            else:
                height = self._draw_block(block, x, cursor, width, depth)
                mids.append(cursor + height / 2)
            cursor += height + m.gap
        self.slots.append((slot_rect, items, mids, depth))
        return cursor - y - m.gap

    def _draw_block(self, block, x, y, width, depth):
        c, m = self.canvas, self.metrics
        height = m.block_height(block)
        if self.ghost:                   # içteki önizleme yüksekliği artırır
            height = self._live_height(block)
        head = (x, y, x + width, y + (m.header if block.is_container else m.row))
        self.block_rects[block.uid] = head
        if block is self.hidden:
            c.create_rectangle(x, y, x + width, y + height, outline=BORDER_HI,
                               dash=(4, 4), tags="prog")
            return height
        self.block_hits.append(((x, y, x + width, y + height), block))
        label, color = BLOCKS[block.kind]
        if not block.is_container:
            self._chip(head, block.kind, label, m, "prog")
            return height

        label = {UNTIL: "Çıkışa ulaşana kadar", IF: "Eğer önü açıksa"}.get(block.kind, label)
        c.create_image(x + width / 2, y + height / 2, tags="prog",
                       image=rounded_box(width, height, m.radius, color, shadow=px(3)))
        cy = y + m.header / 2
        c.create_image(x + px(20), cy, image=icon_image(block.kind, m.icon, INK), tags="prog")
        c.create_text(x + px(36), cy, anchor="w", text=label, fill=INK,
                      font=ui_font(m.font, True), tags="prog")
        if block.kind == REPEAT:
            self._draw_counter(block, x + width, cy)

        cursor = y + m.header
        slots = [block.body] + ([block.orelse] if block.kind == IF else [])
        for number, items in enumerate(slots):
            if number == 1:
                c.create_text(x + px(14), cursor + m.else_h / 2, anchor="w", text="Değilse",
                              fill=INK, font=ui_font(m.font, True), tags="prog")
                cursor += m.else_h
            slot_h = self._live_slot_height(items)
            left = x + m.indent
            c.create_image((left + x + width - px(4)) / 2, cursor + slot_h / 2, tags="prog",
                           image=rounded_box(x + width - px(4) - left, slot_h, m.radius, CARD))
            zone = (left, cursor - m.header * 0.6, x + width, cursor + slot_h + m.foot)
            self._draw_list(items, left + m.pad, cursor + m.pad,
                            width - m.indent - m.pad - px(4) - m.pad, depth + 1, zone)
            cursor += slot_h
        return height

    def _live_height(self, block):
        """Bırakma önizlemesi dahil yükseklik."""
        m = self.metrics
        if not block.is_container:
            return m.row
        height = m.header + self._live_slot_height(block.body) + m.foot
        if block.kind == IF:
            height += m.else_h + self._live_slot_height(block.orelse)
        return height

    def _live_slot_height(self, items):
        m = self.metrics
        entries = self._entries(items)
        if not entries:
            return m.empty + 2 * m.pad
        heights = [max(m.row, int(self.ghost_h * m.k)) if b is None else self._live_height(b)
                   for b in entries]
        return sum(heights) + m.gap * (len(heights) - 1) + 2 * m.pad

    def _draw_counter(self, block, right, cy):
        c, m = self.canvas, self.metrics
        size = px(26 * m.k)
        plus = right - px(10) - size / 2
        value = plus - size / 2 - px(16)
        minus = value - px(16) - size / 2
        for cx, sign, delta in ((minus, "−", -1), (plus, "+", 1)):
            c.create_image(cx, cy, tags="prog",
                           image=rounded_box(size, size, px(7), mix_color(BLOCKS[REPEAT][1], INK, 0.2)))
            c.create_text(cx, cy, text=sign, fill=INK, font=ui_font(m.font + 3, True),
                          tags="prog")
            self.count_hits.append(((cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2),
                                    block, delta))
        c.create_text(value, cy, text=str(block.count), fill=INK,
                      font=ui_font(m.font + 2, True), tags="prog")

    def set_active(self, block):
        if block is not self.active:
            self.active = block
            self.canvas.delete("hl")
            self._draw_highlight()

    def _draw_highlight(self):
        if self.active is None or not self.area:
            return
        rect = self.block_rects.get(self.active.uid)
        if rect:
            w, h = rect[2] - rect[0], rect[3] - rect[1]
            self.canvas.create_image(*_center(rect), tags="hl", image=rounded_box(
                w, h, self.metrics.radius, None, outline="#FFFFFF", width=px(3),
                glow=BLOCKS[self.active.kind][1], glow_size=px(10), glow_alpha=255))
            self.canvas.tag_raise("overlay")

    # ----- olaylar ---------------------------------------------------------
    def _counter_at(self, x, y):
        for rect, block, delta in reversed(self.count_hits):
            if _inside(rect, x, y):
                return block, delta
        return None

    def _block_at(self, x, y):
        for rect, block in reversed(self.block_hits):   # en içteki önce
            if _inside(rect, x, y):
                return rect, block
        return None

    def cursor_at(self, x, y):
        if self.drag:
            return "fleur"
        over_palette = any(_inside(r, x, y) for r, _ in self.palette_rects)
        if self.locked:
            return ""
        if self._counter_at(x, y):
            return "hand2"
        if over_palette or self._block_at(x, y):
            return "hand2"
        return ""

    def _change_count(self, block, delta):
        new = max(MIN_REPEAT, min(MAX_REPEAT, block.count + delta))
        if new != block.count:
            block.count = new
            self.draw_program()
            self.on_change()

    def press(self, x, y):
        if self.settling:
            return False
        source = None
        for rect, kind in self.palette_rects:
            if _inside(rect, x, y):
                source = ("palette", kind, rect)
        if not source and _inside(self.drop_area, x, y):
            hit = self._counter_at(x, y)
            if hit and not self.locked:
                self._change_count(*hit)
                return True
            found = self._block_at(x, y)
            if found:
                _, block = found
                source = ("program", block, self.block_rects[block.uid])
        if not source:
            return False
        if self.locked:
            self.on_message("Robot çalışırken bloklar kilitli. Önce “Durdur”a bas.")
            return True
        self.pending = (source, x, y)
        return True

    def motion(self, x, y):
        if self.pending and not self.drag:
            _, start_x, start_y = self.pending
            if abs(x - start_x) + abs(y - start_y) < px(6):
                return
            self._start_drag()
        if not self.drag:
            return
        cx, cy = x + self.drag["dx"], y + self.drag["dy"]
        old_x, old_y = self.drag["pos"]
        self.canvas.move("drag", cx - old_x, cy - old_y)
        self.drag["pos"] = (cx, cy)
        self._update_target(x, y)

    def _start_drag(self):
        (kind_of_source, item, rect), start_x, start_y = self.pending
        origin = None
        if kind_of_source == "palette":
            block = Block(item)
        else:
            block = item
            origin = remove_block(self.program, block)
        cx, cy = _center(rect)
        self.ghost_h = min(Metrics().block_height(block), px(170))
        self.fixed_k = self._fit_scale(self.ghost_h)
        self.drag = dict(block=block, origin=origin, dx=cx - start_x, dy=cy - start_y,
                         pos=(cx, cy), size=(rect[2] - rect[0], rect[3] - rect[1]))
        self.pending = None
        self._draw_floating(grow=1.08)
        self.draw_program()

    def _draw_floating(self, grow):
        c = self.canvas
        c.delete("drag")
        block = self.drag["block"]
        cx, cy = self.drag["pos"]
        w, h = self.drag["size"]
        w, h = min(w, px(280)) * grow, min(h, px(40)) * grow
        label, color = BLOCKS[block.kind]
        m = Metrics()
        c.create_image(cx, cy, tags="drag",
                       image=rounded_box(w, h, m.radius, color, shadow=px(12 if grow > 1 else 3)))
        c.create_image(cx - w / 2 + px(20), cy, image=icon_image(block.kind, m.icon, INK),
                       tags="drag")
        inner = count_blocks(block.body) + count_blocks(block.orelse)
        if inner:
            label += f"  (+{inner})"
        c.create_text(cx - w / 2 + px(36), cy, anchor="w", text=label, fill=INK,
                      font=ui_font(14 * grow, True), tags="drag")

    def _update_target(self, x, y):
        over_trash = _inside(self.trash_area, x, y) or _inside(self.palette_area, x, y)
        target = None
        if not over_trash and _inside(self.drop_area, x, y):
            best = None
            for slot in self.slots:
                if _inside(slot[0], x, y) and (best is None or slot[3] >= best[3]):
                    best = slot
            if best:
                _, items, mids, _ = best
                target = (items, sum(1 for mid in mids if y > mid))
        same = (target is None and self.ghost is None) or (
            target and self.ghost and target[0] is self.ghost[0] and target[1] == self.ghost[1])
        if over_trash != self.trash_hot:
            self.draw_trash(hot=over_trash)
            self.canvas.tag_raise("drag")
        if not same:
            self.ghost = target
            self.draw_program()

    def release(self, x, y):
        if self.pending:
            (kind_of_source, item, rect), _, _ = self.pending
            self.pending = None
            if kind_of_source == "palette":       # tıklayınca sona ekle
                block = Block(item)
                if self._room_for(block):
                    self.drag = dict(block=block, origin=None, pos=_center(rect),
                                     size=(rect[2] - rect[0], rect[3] - rect[1]))
                    self._settle((self.program, len(self.program)))
            return
        if not self.drag:
            return
        self._update_target(x, y)
        block, origin = self.drag["block"], self.drag["origin"]
        over_trash = _inside(self.trash_area, x, y) or _inside(self.palette_area, x, y)
        if over_trash:
            self._discard()
        elif self.ghost and (origin or self._room_for(block)):
            self._settle(self.ghost)
        elif origin:
            self._settle(origin)          # geçersiz yer: eski yerine dön
        else:
            self._discard()

    def _room_for(self, block):
        if count_blocks(self.program) + count_blocks([block]) > MAX_BLOCKS:
            self.on_message(f"En fazla {MAX_BLOCKS} blok kullanabilirsin. "
                            "Döngülerle programı kısaltmayı dene!")
            return False
        return True

    def _settle(self, target):
        """Bloğu hedefe koyar ve süzülerek yerine oturtur."""
        items, index = target
        block = self.drag["block"]
        items.insert(index, block)
        self.drag["origin"] = None      # blok artık listede; iptalde kopyalanmasın
        self.ghost = None
        self.fixed_k = None
        self.hidden = block
        self.settling = True
        self.draw_trash()
        self.draw_program()
        rect = self.block_rects[block.uid]
        start = self.drag["pos"]
        end = _center(rect)
        self.drag["size"] = (rect[2] - rect[0], rect[3] - rect[1])
        self._draw_floating(grow=1.0)

        def update(p):
            cx = start[0] + (end[0] - start[0]) * p
            cy = start[1] + (end[1] - start[1]) * p
            old_x, old_y = self.drag["pos"]
            self.canvas.move("drag", cx - old_x, cy - old_y)
            self.drag["pos"] = (cx, cy)

        def done():
            self.canvas.delete("drag")
            self._clear_drag()
            self.draw_program()
            self.on_change()

        self.anim.tween(0.18, update, done, ease_out, tag="ws")

    def _discard(self):
        self.canvas.delete("drag")
        self._clear_drag()
        self.draw_trash()
        self.draw_program()
        self.on_change()

    def right_click(self, x, y):
        if self.drag or self.settling or not _inside(self.drop_area, x, y):
            return
        found = self._block_at(x, y)
        if not found:
            return
        if self.locked:
            self.on_message("Robot çalışırken bloklar kilitli. Önce “Durdur”a bas.")
            return
        remove_block(self.program, found[1])
        self.draw_program()
        self.on_change()

    def wheel(self, x, y, direction):
        """Fare tekerleği ile Tekrarla sayısını değiştirir."""
        found = self._block_at(x, y)
        if found and found[1].kind == REPEAT and not self.locked and not self.drag:
            self._change_count(found[1], direction)


# ==========================================================================
# EKRANLAR
# ==========================================================================
GAME_NAME = "Rota Kodu"
_button_ids = _counter(1)

# Açıklamalar penceresi: (simge/blok, başlık, ilk açıldığı bölüm, metin)
HELP = (
    (FORWARD, "İleri Git", 1,
     "Robotu baktığı yöne bir kare ilerletir. Duvara çarparsa program durur."),
    (LEFT, "Sola / Sağa Dön", 2,
     "Robotu olduğu yerde 90° çevirir. Sağ ve sol, robotun baktığı yöne göredir."),
    (BACK, "Geri Git", 3,
     "Robot yüzünü çevirmeden bir kare geri gider. Yan yoldan çıkmak için birebir."),
    (REPEAT, "Tekrarla (N)", 4,
     "İçindeki blokları N kez çalıştırır. Sayıyı + ve − ile ya da fare tekeriyle değiştir."),
    (UNTIL, "Çıkışa Ulaşana Kadar", 6,
     "İçindeki blokları robot açık kapıya varana kadar tekrar eder; saymana gerek yok."),
    (IF, "Eğer Önü Açıksa / Değilse", 7,
     "Önündeki kare boşsa üstteki, duvarsa “Değilse” bölümündeki bloklar çalışır."),
    ("coin", "Altınlar ve kapı", 1,
     "Tüm altınlar toplanınca kapı açılır. Bölümü bitirince altınlar cüzdanına girer; "
     "“İpucu” ile harcarsın."),
    ("step", "Programı kurmak", 1,
     "Bloğu sürükle ya da tıkla. Sağ tık veya çöp kutusu siler. “Adım Adım” ile tek tek izle."),
)

TUTORIALS = {
    FORWARD: ("İlk blok: İleri Git",
                "Bloğu ortadaki alana sürükle, sonra “Çalıştır”a bas. "
                "Altınların hepsini toplayınca kapı açılır; kapıya ulaşınca bölüm biter."),
    LEFT: ("Yeni bloklar: Sola ve Sağa Dön",
             "Robotu olduğu yerde 90° çevirir. Sağ ve sol, robotun baktığı yöne göredir."),
    BACK: ("Yeni blok: Geri Git",
             "Robot yüzünü çevirmeden bir kare geriye gider."),
    REPEAT: ("Yeni blok: Tekrarla",
               "İçine bıraktığın blokları N kez çalıştırır. Sayıyı + ve − ile değiştir."),
    UNTIL: ("Yeni blok: Çıkışa Kadar",
               "İçindekileri kapıya varana kadar tekrar eder. Bundan sonra altınlar "
               "yan yollarda: kapı kilitli kalmasın!"),
    IF: ("Yeni blok: Eğer / Değilse",
           "Robotun önü açıksa üst kısım, duvar varsa “Değilse” kısmı çalışır."),
}


class Button:
    STYLES = {
        "primary": (ACCENT, "#F3E3C3", INK, ACCENT),
        "gold": (GOLD, None, INK, GOLD),
        "normal": (RAISED, BORDER_HI, TEXT, None),
        "danger": (RAISED, RED, "#FDA4AF", None),
        "selected": (mix_color(RAISED, ACCENT, 0.2), ACCENT, ACCENT, None),
    }

    def __init__(self, screen, rect, text, command, style="normal", icon=None,
                 size=14, tag=""):
        self.c = screen.c
        x, y, w, h = rect
        self.rect = (x, y, x + w, y + h)
        self.text, self.command, self.style = text, command, style
        self.icon, self.size = icon, size
        self.enabled, self.hover = True, False
        self.tag = f"btn{next(_button_ids)}"
        # tag verilen butonlar bir açılır pencereye aittir: onunla aynı katmanda kalır.
        self.tags = (self.tag, tag, "overlay") if tag else (self.tag,)
        self.draw()

    def draw(self):
        c = self.c
        c.delete(self.tag)
        x0, y0, x1, y1 = self.rect
        w, h = x1 - x0, y1 - y0
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 - (px(2) if self.hover else 0)
        fill, outline, color, glow = self.STYLES[self.style]
        if not self.enabled:
            fill, outline, color, glow = CARD, BORDER, "#7E6B80", None
        elif self.hover:
            fill = mix_color(fill, "#FFFFFF", 0.14)
            outline = outline and mix_color(outline, "#FFFFFF", 0.25)
        glow_size = px(14 if self.hover else 9) if glow else 0
        c.create_image(cx, cy, tags=self.tags, image=rounded_box(
            w, h, px(12), fill, outline=outline, width=1 if outline else 0,
            shadow=px(4), glow=glow, glow_size=glow_size))
        font = ui_font(self.size, True)
        text_w = tkfont.Font(font=font).measure(self.text) if self.text else 0
        icon_size = px(self.size + 3) if self.icon else 0
        space = px(8) if self.icon and self.text else 0
        left = cx - (icon_size + space + text_w) / 2
        if self.icon:
            c.create_image(left + icon_size / 2, cy, image=icon_image(self.icon, icon_size, color),
                           tags=self.tags)
        if self.text:
            c.create_text(left + icon_size + space, cy, anchor="w", text=self.text,
                          fill=color, font=font, tags=self.tags)
        c.tag_raise("overlay")     # yeniden çizilen buton pencerenin üstüne çıkmasın

    def contains(self, x, y):
        x0, y0, x1, y1 = self.rect
        return self.enabled and x0 <= x <= x1 and y0 <= y <= y1

    def set_hover(self, value):
        if value != self.hover:
            self.hover = value
            self.draw()

    def set(self, enabled=None, style=None):
        changed = False
        if enabled is not None and enabled != self.enabled:
            self.enabled, changed = enabled, True
            self.hover = self.hover and enabled
        if style is not None and style != self.style:
            self.style, changed = style, True
        if changed:
            self.draw()


class Screen:
    def __init__(self, app):
        self.app = app
        self.c = app.canvas
        self.anim = app.anim
        self.buttons: list = []
        self.w = self.h = 0
        self.popup = None            # açık pencereyi çizen işlev
        self.popup_buttons: list = []

    def draw(self, w, h):
        self.w, self.h = w, h
        self.buttons = []
        self.build(w, h)
        if self.popup:
            self.popup()

    # ----- açılır pencereler ------------------------------------------------
    def open_popup(self, draw):
        if not self.popup:
            self.popup = draw
            self.c.configure(cursor="")
            draw()

    def close_popup(self):
        self.popup = None
        self.popup_buttons = []
        self.c.delete("help")

    def open_help(self):
        self.open_popup(self._draw_help)

    def _draw_help(self):
        c, w, h = self.c, self.w, self.h
        c.delete("help")
        tags = ("help", "overlay")
        c.create_image(w / 2, h / 2, image=veil(w, h, 205), tags=tags)
        pw, ph = min(w - px(40), px(940)), min(h - px(24), px(610))
        x, y = (w - pw) / 2, (h - ph) / 2
        self.popup_frame(x, y, pw, ph, tags)
        c.create_text(x + px(28), y + px(36), anchor="w", text="Açıklamalar",
                      fill=TEXT, font=ui_font(24, True), tags=tags)
        gap, head, foot = px(12), px(70), px(74)
        cw = (pw - 2 * px(24) - gap) // 2
        ch = (ph - head - foot - 3 * gap) // 4
        for index, (kind, title, level, body) in enumerate(HELP):
            cx0 = x + px(24) + (index % 2) * (cw + gap)
            cy0 = y + head + (index // 2) * (ch + gap)
            c.create_image(cx0 + cw / 2, cy0 + ch / 2, tags=tags, image=rounded_box(
                cw, ch, px(14), RAISED, outline=BORDER, width=1))
            bx, by, size = cx0 + px(34), cy0 + ch / 2, px(40)
            if kind == "coin":
                c.create_image(bx, by, image=coin_image(size), tags=tags)
            else:
                color = BLOCKS[kind][1] if kind in BLOCKS else MUTED
                c.create_image(bx, by, tags=tags,
                               image=rounded_box(size, size, px(11), color))
                c.create_image(bx, by, image=icon_image(kind, px(24), INK), tags=tags)
            tx = cx0 + px(66)
            c.create_text(tx, cy0 + px(20), anchor="w", text=title, fill=TEXT,
                          font=ui_font(14, True), tags=tags)
            if level > 1:
                c.create_text(cx0 + cw - px(14), cy0 + px(20), anchor="e",
                              text=f"Bölüm {level}+", fill=MUTED, font=ui_font(11),
                              tags=tags)
            c.create_text(tx, cy0 + px(36), anchor="nw", text=body, fill=MUTED,
                          width=cw - px(80), font=ui_font(12), tags=tags)
        self.popup_buttons = [Button(
            self, (w / 2 - px(90), y + ph - px(60), px(180), px(44)), "Kapat",
            self.close_popup, "primary", size=14, tag="help")]
        c.addtag_withtag("overlay", "help")

    def build(self, w, h):
        raise NotImplementedError

    def start(self):
        """Geçiş bitince sürekli animasyonları başlatır."""

    def stop(self):
        self.anim.cancel("screen")

    def button(self, *args, **kwargs):
        button = Button(self, *args, **kwargs)
        self.buttons.append(button)
        return button

    def button_at(self, x, y):
        for button in reversed(self.buttons):
            if button.contains(x, y):
                return button
        return None

    def press(self, x, y):
        if self.popup:
            for button in self.popup_buttons:
                if button.contains(x, y):
                    button.command()
                    break
            return True
        button = self.button_at(x, y)
        if button:
            button.command()
            return True
        return False

    def motion(self, x, y):
        if self.popup:
            over = False
            for button in self.popup_buttons:
                button.set_hover(button.contains(x, y))
                over = over or button.hover
            self.c.configure(cursor="hand2" if over else "")
            return
        target = self.button_at(x, y)
        for button in list(self.buttons):
            button.set_hover(button is target)
        self.c.configure(cursor="hand2" if target else "")

    def release(self, x, y):
        pass

    def right_click(self, x, y):
        pass

    def wheel(self, x, y, direction):
        pass

    def back(self):
        pass

    def escape(self):
        if self.popup:
            self.close_popup()
        else:
            self.back()

    def background(self, band=28, glow=0.5):
        w, h, band = self.w, self.h, px(band)
        self.c.create_image(w / 2, h / 2,
                            image=menu_backdrop(w, h, int(w * glow)))
        self.c.create_image(w / 2, band / 2, image=kilim_band(w, band))
        self.c.create_image(w / 2, h - band / 2, image=kilim_band(w, band, True))

    def hang_lanterns(self, spots, size=92):
        """spots: (x, zincir boyu) çiftleri; zincir üst bordürden sarkar."""
        size, top = px(size), px(28)
        self.lanterns = []
        for index, (x, length) in enumerate(spots):
            chain = self.c.create_line(x, top, x, top + length, fill="#A9793A", width=px(2))
            item = self.c.create_image(x, top + length + size * 0.33,
                                       image=lantern(size))
            self.lanterns.append(((x, top), length, size, index * 1.9, chain, item))

    def swing_lanterns(self, now):
        for (ax, ay), length, size, phase, chain, item in self.lanterns:
            angle = math.sin(now * 1.3 + phase) * 0.07
            ex, ey = ax + math.sin(angle) * length, ay + math.cos(angle) * length
            self.c.coords(chain, ax, ay, ex, ey)
            self.c.coords(item, ex + math.sin(angle) * size * 0.33, ey + size * 0.33)

    def popup_frame(self, x, y, w, h, tags=""):
        """Safran çerçeveli, üstünde kilim şeridi olan pencere."""
        self.c.create_image(x + w / 2, y + h / 2, tags=tags, image=rounded_box(
            w, h, px(22), CARD, outline=ACCENT, width=px(2), shadow=px(18)))
        self.c.create_image(x + w / 2, y + px(9), tags=tags,
                            image=kilim_band(int(w - px(56)), px(12)))

    def card(self, x, y, w, h, fill=CARD, radius=16, outline=BORDER, **extra):
        extra.setdefault("shadow", px(10))
        self.c.create_image(x + w / 2, y + h / 2, image=rounded_box(
            w, h, px(radius), fill, outline=outline, width=1, **extra))

    def text(self, x, y, text, size=14, color=TEXT, bold=False, **kwargs):
        return self.c.create_text(x, y, text=text, fill=color,
                                  font=ui_font(size, bold), **kwargs)


# ==========================================================================
class MenuScreen(Screen):
    def build(self, w, h):
        band = px(28)
        left_w, gap = px(330), px(80)
        side = max(px(300), min(px(410), int(w - left_w - gap - px(140))))
        arch_h = min(int(side * 1.22), h - 2 * band - px(36))
        side = min(side, int(arch_h / 1.1))
        x = (w - left_w - gap - side) / 2
        cx, cy = x + left_w + gap + side / 2, h / 2
        self.background(glow=cx / w)

        first, second = GAME_NAME.upper().split()
        y = h / 2 - px(244)
        mid = x + left_w / 2
        for word, dy, color in ((first, 0, CREAM), (second, 70, SAFFRON)):
            for offset, tint in ((5, MADDER), (0, color)):
                self.c.create_text(mid + px(offset), y + px(dy + offset), text=word,
                                   anchor="n", fill=tint, font=("Georgia", -px(66), "bold"))
        self.c.create_image(mid, y + px(160), image=divider(left_w, px(18)))
        self.text(mid, y + px(188), "Blokları diz, robotu çıkışa ulaştır.",
                  15, "#C9B9A6")

        progress = self.app.progress
        number = progress.next_level(len(LEVELS))
        label = f"Devam Et · Bölüm {number}" if progress.stars else "Oyna"
        top = y + px(216)
        self.button((x, top, left_w, px(56)), label,
                    lambda: self.app.open_level(number), "primary", "play", 17)
        self.button((x, top + px(68), left_w, px(52)), "Bölümler",
                    self.app.open_levels, "normal", "grid", 16)
        self.button((x, top + px(132), left_w, px(52)), "Açıklamalar",
                    self.open_help, "normal", "help", 16)
        self.button((x, top + px(196), left_w, px(52)), "Çıkış",
                    self.app.quit, "normal", "clear", 16)

        self.c.create_image(cx, cy, image=arch_niche(side, arch_h))
        floor = cy + arch_h * 0.36
        self.c.create_image(cx, floor, image=rounded_box(
            int(side * 0.60), px(16), px(4), TERRA, outline=SAFFRON, width=px(2)))
        self.robot_size = int(side * 0.64)
        self.robot_pos = (cx, floor - self.robot_size * 0.45)
        self.robot_item = self.c.create_image(
            *self.robot_pos, image=mascot(self.robot_size, 0))

        # kemerin iki yanında sallanan fenerler
        edge = side / 2 + px(30)
        self.hang_lanterns([(lx, h * drop) for lx, drop in ((cx - edge, 0.17), (cx + edge, 0.27))
                            if lx + px(31) <= w])

    def start(self):
        self.anim.add_ticker("menu", self._tick, tag="screen")

    def _tick(self, _dt, now):
        frame = int(now * 12) % 16
        cx, cy = self.robot_pos
        self.c.coords(self.robot_item, cx, cy + math.sin(now * 2) * px(4))
        blink = now % 3.4 > 3.22          # arada bir mutlu mutlu göz kırpar
        self.c.itemconfigure(self.robot_item,
                             image=mascot(self.robot_size, frame, blink))
        self.swing_lanterns(now)


# ==========================================================================
class LevelCard:
    """Bölüm kartı; altında kırmızı zorluk barı vardır."""

    def __init__(self, screen, level, rect):
        self.screen, self.level = screen, level
        x, y, w, h = rect
        self.rect = (x, y, x + w, y + h)
        self.enabled = screen.app.progress.is_unlocked(level.number)
        self.hover = False
        self.tag = f"btn{next(_button_ids)}"
        self.draw()

    def draw(self):
        c, level, progress = self.screen.c, self.level, self.screen.app.progress
        c.delete(self.tag)
        x0, y0, x1, y1 = self.rect
        w = x1 - x0
        card_h = (y1 - y0) - px(40)
        lift = px(5) if self.hover else 0
        cx, top = (x0 + x1) / 2, y0 - lift
        stars = progress.stars.get(level.number, 0)
        current = self.enabled and level.number not in progress.stars
        fill = CARD if self.enabled else "#1A1128"
        outline = ACCENT if (current or self.hover) else BORDER
        glow = ACCENT if (current or self.hover) else None
        c.create_image(cx, top + card_h / 2, tags=self.tag, image=rounded_box(
            w, card_h, px(16), fill, outline=outline, width=px(2) if glow else 1,
            shadow=px(8), glow=glow, glow_size=px(10) if glow else 0, glow_alpha=130))

        def text(y, value, size, color=TEXT, bold=False):
            c.create_text(cx, y, text=value, fill=color, font=ui_font(size, bold), tags=self.tag)

        dim = TEXT if self.enabled else "#87748C"
        c.create_image(cx, top + px(8), tags=self.tag,
                       image=kilim_band(int(w - px(36)), px(9)))
        text(top + card_h * 0.18, level.group, 12, MUTED if self.enabled else "#87748C")
        c.create_text(cx, top + card_h * 0.36, text=str(level.number), tags=self.tag,
                      fill=SAFFRON if self.enabled else dim, font=title_font(46))
        if self.enabled:
            text(top + card_h * 0.62, level.name, 14, dim, True)
            size = px(24)
            for i in range(3):
                c.create_image(cx + (i - 1) * px(28), top + card_h * 0.82,
                               image=star_image(size, i < stars), tags=self.tag)
        else:
            text(top + card_h * 0.62, "Kilitli", 14, dim, True)
            c.create_image(cx, top + card_h * 0.82, image=icon_image("lock", px(24), "#87748C"),
                           tags=self.tag)

        # zorluk barı (kartın altında)
        label_y = y1 - px(24)
        c.create_text(x0 + px(4), label_y, anchor="w", text="Zorluk", fill=MUTED,
                      font=ui_font(11), tags=self.tag)
        c.create_text(x1 - px(4), label_y, anchor="e", text=f"{level.difficulty}/5",
                      fill=MUTED, font=ui_font(11, True), tags=self.tag)
        bar_w, bar_h = w - px(8), px(9)
        bar_y = y1 - px(8)
        c.create_image(cx, bar_y, tags=self.tag,
                       image=rounded_box(bar_w, bar_h, bar_h // 2, "#3A1F2B"))
        fill_w = int(bar_w * level.difficulty / 5)
        c.create_image(x0 + px(4) + fill_w / 2, bar_y, tags=self.tag,
                       image=rounded_box(fill_w, bar_h, bar_h // 2, DIFFICULTY_RED))

    def contains(self, x, y):
        x0, y0, x1, y1 = self.rect
        return self.enabled and x0 <= x <= x1 and y0 <= y <= y1

    def set_hover(self, value):
        if value != self.hover:
            self.hover = value
            self.draw()

    def command(self):
        self.screen.app.open_level(self.level.number)


class LevelsScreen(Screen):
    def build(self, w, h):
        self.background()
        margin, gap = px(48), px(18)
        content_w = min(w - 2 * margin, px(1180))
        left = (w - content_w) / 2
        cell_w = (content_w - 4 * gap) / 5
        cell_h = min((h - px(200) - gap) / 2, px(290))
        top = max(px(100), (h - 2 * cell_h - gap) / 2)
        self.c.create_text(left, top - px(50), text="Bölümler", anchor="w",
                           fill=CREAM, font=title_font(34))
        self.c.create_image(left + px(330), top - px(50),
                            image=divider(px(220), px(16)))
        total = self.app.progress.total_stars
        item = self.text(left + content_w, top - px(50), f"{total} / {3 * len(LEVELS)}",
                         16, MUTED, anchor="e")
        self.c.create_image(self.c.bbox(item)[0] - px(16), top - px(50),
                            image=star_image(px(20)))
        item = self.text(self.c.bbox(item)[0] - px(48), top - px(50),
                         f"{self.app.progress.balance(COIN_COUNTS)} altın", 16, GOLD,
                         anchor="e")
        self.c.create_image(self.c.bbox(item)[0] - px(16), top - px(50),
                            image=coin_image(px(20)))
        for index, level in enumerate(LEVELS):
            col, row = index % 5, index // 5
            rect = (left + col * (cell_w + gap), top + row * (cell_h + gap), cell_w, cell_h)
            self.buttons.append(LevelCard(self, level, rect))
        bottom = top + 2 * cell_h + gap + px(22)
        self.button((left, min(bottom, h - px(62)), px(160), px(46)), "Ana Menü",
                    self.app.open_menu, icon="home")

    def back(self):
        self.app.open_menu()


# ==========================================================================
class GameScreen(Screen):
    def __init__(self, app, level):
        super().__init__(app)
        self.level = level
        self.program = app.programs.setdefault(level.number, [])
        self.board = Board(self.c, self.anim, app.particles, level)
        self.workspace = Workspace(self.c, self.anim, self.program, level.kinds,
                                   self._program_changed, self.message)
        self.state = "idle"              # idle | running | paused | done
        self.busy = False
        self.runner = None
        self.events = None
        self.steps = 0
        self.toast_text = None
        key = level.new_block
        self.tutorial = key if key and key not in app.progress.seen else None

    # ----- çizim -----------------------------------------------------------
    def build(self, w, h):
        self.workspace.cancel_drag()
        self.background(band=10)
        level = self.level
        margin, top, gap = px(24), px(72), px(16)
        height = h - top - px(20)
        left_w = int(max(px(196), min(w * 0.17, px(236))))
        right_w = int(max(px(350), min(w * 0.37, px(540))))
        mid_w = w - 2 * margin - left_w - right_w - 2 * gap

        self.button((margin, px(14), px(44), px(44)), "", self.app.open_levels,
                    icon="back_arrow", size=17)
        self.text(margin + px(58), px(26), f"Bölüm {level.number} · {level.name}",
                  19, bold=True, anchor="w")
        self.text(margin + px(58), px(50), level.hint, 13, MUTED, anchor="w")

        pill_w = px(200)
        x = w - margin - pill_w
        self.card(x, px(18), pill_w, px(36), radius=18, shadow=0)
        for i in range(3):
            self.c.create_image(x + px(22 + i * 17), px(36), image=star_image(px(16)))
        self.text(x + px(72), px(36), f"en fazla {level.par} blok", 13, anchor="w")
        x -= px(142)
        self.card(x, px(18), px(132), px(36), radius=18, shadow=0)
        self.steps_item = self.text(x + px(66), px(36), "", 13, MUTED)
        x -= px(114)
        self.card(x, px(18), px(104), px(36), radius=18, shadow=0)
        self.c.create_image(x + px(24), px(36), image=coin_image(px(20)))
        self.coin_text = self.text(x + px(64), px(36), "", 14, bold=True)

        palette = (margin, top, left_w, height)
        middle = (margin + left_w + gap, top, mid_w, height)
        right = (w - margin - right_w, top, right_w, height)
        for rect in (palette, middle, right):
            self.card(*rect)

        rx, ry, rw, rh = right
        controls_h = px(146)
        self.board.draw(rx + px(10), ry + px(10), rw - px(20), rh - controls_h - px(26))
        self._build_controls(rx + px(16), ry + rh - controls_h - px(14), rw - px(32))
        self.workspace.draw(palette, middle)
        self.button((margin + px(14), top + height - px(104), left_w - px(28),
                     px(42)), "İpucu", self.open_hint, "gold", icon="bulb", size=13)
        self.button((margin + px(14), top + height - px(56), left_w - px(28),
                     px(42)), "Açıklamalar", self.help_from_game, icon="help", size=13)
        self._show_steps()
        self._refresh_controls()
        if self.toast_text:
            self._draw_toast()
        if self.tutorial:
            self._draw_tutorial()

    def _build_controls(self, x, y, width):
        gap = px(8)
        unit = (width - 2 * gap) / 3.4
        h1, h2, h3 = px(46), px(40), px(34)
        self.run_button = self.button((x, y, unit * 1.4, h1), "Çalıştır", self.run,
                                      "primary", "play")
        self.stop_button = self.button((x + unit * 1.4 + gap, y, unit, h1), "Durdur",
                                       self.stop_run, "danger", "stop", 13)
        self.step_button = self.button((x + unit * 2.4 + 2 * gap, y, unit, h1), "Adım Adım",
                                       self.step, icon="step", size=12)
        half = (width - gap) / 2
        row = y + h1 + gap
        self.button((x, row, half, h2), "Sıfırla", self.reset_run, icon="reset", size=13)
        self.button((x + half + gap, row, half, h2), "Temizle", self.clear, icon="clear", size=13)

        row += h2 + gap + px(4)
        self.text(x, row + h3 / 2, "Hız", 13, MUTED, anchor="w")
        speeds = (0.5, 1, 2, 4)
        start = x + px(36)
        each = (width - px(36) - gap * 3) / 4
        self.speed_buttons = []
        for i, speed in enumerate(speeds):
            button = self.button((start + i * (each + gap), row, each, h3), f"{speed:g}×",
                                 lambda s=speed: self.set_speed(s), size=13)
            self.speed_buttons.append((speed, button))

    def _refresh_controls(self):
        active = self.state in ("running", "paused")
        self.run_button.set(enabled=self.state != "running")
        self.stop_button.set(enabled=active)
        for speed, button in self.speed_buttons:
            button.set(style="selected" if speed == self.app.speed else "normal")

    def _show_steps(self):
        self.c.itemconfigure(self.steps_item, text=f"Adım {self.steps} / {STEP_LIMIT}")
        total = len(self.board.maze.coins)
        self.c.itemconfigure(self.coin_text,
                             text=f"{total - len(self.board.coins_left)} / {total}")

    def _hold(self):
        """Pencere okunurken program beklesin."""
        if self.state == "running":
            self.state = "paused"
            self._refresh_controls()
        self.workspace.cancel_drag()

    def help_from_game(self):
        self._hold()
        self.open_help()

    # ----- ipucu ------------------------------------------------------------
    def open_hint(self):
        self._hold()
        self.open_popup(self._draw_hint)

    def _draw_hint(self):
        c, w, h = self.c, self.w, self.h
        c.delete("help")
        tags = ("help", "overlay")
        progress, number = self.app.progress, self.level.number
        limit, bought = max_hints(self.level), progress.hints.get(number, 0)
        balance, cost = progress.balance(COIN_COUNTS), hint_price(bought + 1)

        specs = []                       # (yazı, komut, stil, simge, etkin)
        if limit == 0:
            body = ("İlk bölümde henüz altının olmadığı için satın alınacak ipucu yok. "
                    "Küçük bir yardım: kapı tam karşında, üç kare ileride.")
        elif bought < limit:
            body = ("İpucu, çözümün sıradaki parçasını yerleştirir ve nasıl ilerleyeceğini "
                    "anlatır. Şu an dizdiğin blokların yerini alır.")
            if bought + 1 == limit:
                body += " Bu son ipucuyla çözümün tamamı yerleşir."
            if balance < cost:
                body += " Şu an altının yetmiyor."
            specs.append((f"Satın al · {cost} altın", self.buy_hint, "gold", "bulb",
                          balance >= cost))
        else:
            body = "Bu bölümdeki bütün ipuçlarını aldın; çözümün tamamı sende."
        if bought:
            specs.append(("Aldığım ipucunu yerleştir (ücretsiz)",
                          lambda: self.place_hint(bought), "normal", "reset", True))
        specs.append(("Vazgeç" if bought < limit else "Kapat", self.close_popup,
                      "normal", "clear", True))

        c.create_image(w / 2, h / 2, image=veil(w, h, 205), tags=tags)
        pw = min(w - px(40), px(520))
        ph = px(232 + 54 * len(specs))
        x, y = (w - pw) / 2, (h - ph) / 2
        self.popup_frame(x, y, pw, ph, tags)
        c.create_text(x + px(28), y + px(36), anchor="w", text=f"İpucu · Bölüm {number}",
                      fill=TEXT, font=ui_font(22, True), tags=tags)
        c.create_image(x + px(42), y + px(84), image=coin_image(px(28)), tags=tags)
        c.create_text(x + px(64), y + px(84), anchor="w", text=f"Cüzdanında {balance} altın",
                      fill=GOLD, font=ui_font(16, True), tags=tags)
        if limit:
            c.create_text(x + pw - px(28), y + px(84), anchor="e",
                          text=f"Alınan ipucu: {bought} / {limit}", fill=MUTED,
                          font=ui_font(13), tags=tags)
            each = (pw - px(56) - px(6) * (limit - 1)) / limit
            for i in range(limit):
                c.create_image(x + px(28) + i * (each + px(6)) + each / 2,
                               y + px(114), tags=tags, image=rounded_box(
                                   each, px(8), px(4),
                                   GOLD if i < bought else BORDER_HI))
        c.create_text(x + px(28), y + px(134), anchor="nw", text=body, fill=TEXT,
                      width=pw - px(56), font=ui_font(13), tags=tags)
        self.popup_buttons = []
        top = y + px(220)
        for text, command, style, icon, enabled in specs:
            button = Button(self, (x + px(28), top, pw - px(56), px(44)), text,
                            command, style, icon, 14, tag="help")
            button.set(enabled=enabled)
            self.popup_buttons.append(button)
            top += px(54)

    def buy_hint(self):
        number = self.level.number
        if self.app.progress.buy_hint(number, max_hints(self.level), COIN_COUNTS):
            self.place_hint(self.app.progress.hints[number])

    def place_hint(self, step):
        self.close_popup()
        self.reset_run()
        self.workspace.cancel_drag()
        self.program[:] = hint_program(self.level, step)
        self.workspace.draw_program()
        self.note_step = step
        self.open_popup(self._draw_note)

    def _draw_note(self):
        """Yerleşen ipucunun açıklaması ve sıradaki adım."""
        c, w, h = self.c, self.w, self.h
        c.delete("help")
        tags = ("help", "overlay")
        step, limit = self.note_step, max_hints(self.level)
        placed, ahead = HINT_NOTES[self.level.number][step - 1]
        pw = min(w - px(40), px(540))
        wrap = pw - px(56)

        def height(text):
            probe = c.create_text(0, 0, anchor="nw", text=text, width=wrap, font=ui_font(14))
            box = c.bbox(probe)
            c.delete(probe)
            return box[3] - box[1]

        first, second = height(placed), height(ahead)
        ph = px(222) + first + second
        x, y = (w - pw) / 2, (h - ph) / 2
        c.create_image(w / 2, h / 2, image=veil(w, h, 190), tags=tags)
        self.popup_frame(x, y, pw, ph, tags)
        c.create_text(x + px(28), y + px(36), anchor="w", text=f"İpucu {step} / {limit}",
                      fill=TEXT, font=ui_font(22, True), tags=tags)
        top = y + px(68)
        for heading, color, body, size in (("Yerleşen parça", ACCENT, placed, first),
                                           ("Sırada ne yapmalısın?", GOLD, ahead, second)):
            c.create_text(x + px(28), top, anchor="nw", text=heading, fill=color,
                          font=ui_font(13, True), tags=tags)
            c.create_text(x + px(28), top + px(24), anchor="nw", text=body, fill=TEXT,
                          width=wrap, font=ui_font(14), tags=tags)
            top += px(42) + size
        self.popup_buttons = [Button(
            self, (x + px(28), y + ph - px(64), wrap, px(44)),
            "Tamam, deneyeyim" if step < limit else "Tamam", self.close_popup, "primary",
            size=14, tag="help")]

    def start(self):
        self.anim.add_ticker("board", self.board.tick, tag="screen")

    def stop(self):
        self.anim.cancel("step")
        self.anim.cancel("toast")
        self.workspace.cancel_drag()
        self.anim.cancel("screen")

    # ----- çalıştırma ------------------------------------------------------
    def _begin(self, state):
        self.hide_message()
        self.anim.cancel("step")
        self.board.reset()
        self.runner = Runner(self.program, self.board.maze)
        self.events = self.runner.run()
        self.state, self.busy, self.steps = state, False, 0
        self.workspace.locked = True
        self._show_steps()

    def run(self):
        if self.workspace.drag:
            return
        if self.state == "running":
            return
        if self.state == "paused":
            self.state = "running"
            self.hide_message()
        else:
            self._begin("running")
        self._refresh_controls()
        if not self.busy:
            self._advance()

    def step(self):
        if self.workspace.drag:
            return
        if self.state == "running":      # çalışırken: bu adımdan sonra duraklat
            self.state = "paused"
            self._refresh_controls()
            return
        if self.state != "paused":
            self._begin("paused")
            self._refresh_controls()
        if not self.busy:
            self._advance()

    def stop_run(self):
        if self.state not in ("running", "paused"):
            return
        self.anim.cancel("step")
        self.app.particles.clear()
        self.board.snap(self.runner.x, self.runner.y, self.runner.heading)
        self.board.set_coins(self.runner.coins_left)
        self.steps = self.runner.steps
        self._show_steps()
        self._finish("idle")

    def reset_run(self):
        self.anim.cancel("step")
        self.app.particles.clear()
        self.hide_message()
        self.board.reset()
        self.steps = 0
        self._show_steps()
        self._finish("idle")

    def clear(self):
        self.reset_run()
        self.workspace.cancel_drag()
        self.program.clear()
        self.workspace.draw_program()

    def set_speed(self, speed):
        self.app.speed = speed
        self._refresh_controls()

    def _finish(self, state):
        self.state, self.busy = state, False
        self.workspace.locked = False
        self.workspace.set_active(None)
        self._refresh_controls()

    def _advance(self):
        event = next(self.events, None)
        if event is None:
            self._finish("done")
            return
        self.busy = True
        self.workspace.set_active(event.block)
        self.steps = self.runner.steps
        self._show_steps()
        pace = 1 / self.app.speed
        if event.type == MOVE:
            self.board.move_to(event.x, event.y, 0.42 * pace,
                               lambda: self._arrived(event))
        elif event.type == TURN:
            self.board.turn(event.turn, 0.34 * pace, self._after_action)
        elif event.type == CHECK:
            self.anim.tween(0.26 * pace, done=self._after_check, tag="step")
        elif event.type == BUMP:
            self.board.bump(event.delta, 0.65, lambda: self._fail(event.message))
        elif event.type == WIN:
            self.anim.tween(0.55, done=self._win, tag="step")
        else:
            self._fail(event.message)

    def _after_action(self, reached_exit=False):
        self.busy = False
        if self.state == "running" or reached_exit:
            self._advance()

    def _arrived(self, event):
        if event.coin:
            self.board.collect((event.x, event.y))
            self._show_steps()
        at_exit = (event.x, event.y) == self.board.maze.exit
        if at_exit and event.left:
            self.message(f"Kapı kilitli! {event.left} altın daha topla.")
        self._after_action(at_exit and not event.left)

    def _after_check(self):
        # Koşul kontrolü tek başına adım sayılmaz; sonraki harekete geç.
        self.busy = False
        self._advance()

    def _fail(self, message):
        self._finish("done")
        self.message(message)

    def _win(self):
        used = count_blocks(self.program)
        stars = self.level.stars(used)
        saved = self.app.progress.complete(self.level.number, stars)
        steps = self.runner.steps
        self._finish("done")
        self.app.show(WinScreen(self.app, self.level, stars, used, steps, saved))

    # ----- mesaj ve eğitim balonu ------------------------------------------
    def message(self, text):
        self.toast_text = text
        self._draw_toast()
        self.anim.cancel("toast")
        self.anim.tween(7.0, done=self.hide_message, tag="toast")

    def _draw_toast(self):
        c = self.c
        c.delete("toast")
        area = self.workspace.drop_area
        if not area:
            return
        cx = (area[0] + area[2]) / 2
        width = area[2] - area[0] - px(28)
        bottom = self.workspace.trash_area[1] - px(10)
        item = c.create_text(cx, 0, text=self.toast_text, width=width - px(32),
                             fill=TEXT, font=ui_font(14, True), justify="center",
                             tags=("toast", "overlay"))
        box = c.bbox(item)
        height = box[3] - box[1] + px(28)
        c.coords(item, cx, bottom - height / 2)
        c.create_image(cx, bottom - height / 2, tags=("toast", "overlay"), image=rounded_box(
            width, height, px(12), "#4A1E28", outline=ACCENT, width=px(2), shadow=px(8)))
        c.tag_raise(item)
        c.tag_raise("help")
        self.toast_rect = (cx - width / 2, bottom - height, cx + width / 2, bottom)

    def hide_message(self):
        self.toast_text = None
        self.c.delete("toast")

    def _draw_tutorial(self):
        c = self.c
        c.delete("tutorial")
        title, body = TUTORIALS[self.tutorial]
        anchor = self.workspace.palette_rect_of(self.tutorial)
        x = anchor[2] + px(30)
        cy = (anchor[1] + anchor[3]) / 2
        w = px(320)
        probe = c.create_text(0, 0, anchor="nw", text=body, width=w - px(40),
                              font=ui_font(13))
        box = c.bbox(probe)
        c.delete(probe)
        h = box[3] - box[1] + px(128)
        y = max(px(76), min(cy - px(50), self.h - h - px(16)))
        tags = ("tutorial", "overlay")
        c.create_image(x + w / 2, y + h / 2, tags=tags, image=rounded_box(
            w, h, px(16), RAISED, outline=ACCENT, width=px(2),
            shadow=px(14), glow=ACCENT, glow_size=px(10), glow_alpha=120))
        c.create_polygon(x - px(14), cy, x + px(2), cy - px(12),
                         x + px(2), cy + px(12), fill=ACCENT, outline="", tags=tags)
        c.create_text(x + px(20), y + px(28), anchor="w", text=title, fill=ACCENT,
                      font=ui_font(15, True), tags=tags)
        c.create_text(x + px(20), y + px(52), anchor="nw", text=body, fill=TEXT,
                      width=w - px(40), font=ui_font(13), tags=tags)
        self.ok_button = Button(self, (x + w - px(132), y + h - px(54), px(112),
                                       px(38)), "Anladım", self._close_tutorial,
                                "primary", size=13, tag="tutorial")
        c.addtag_withtag("overlay", "tutorial")

    def _close_tutorial(self):
        self.app.progress.seen.add(self.tutorial)
        self.app.progress.save()
        self.tutorial = None
        self.c.delete("tutorial")

    # ----- olaylar ---------------------------------------------------------
    def press(self, x, y):
        if self.popup:
            super().press(x, y)
            return
        if self.tutorial:                # balon açıkken yalnızca balon ve geri
            if self.ok_button.contains(x, y):
                self._close_tutorial()
            elif self.buttons[0].contains(x, y):
                self.buttons[0].command()
            return
        if self.toast_text:
            x0, y0, x1, y1 = self.toast_rect
            if x0 <= x <= x1 and y0 <= y <= y1:
                self.hide_message()
                return
        if not super().press(x, y):
            self.workspace.press(x, y)

    def motion(self, x, y):
        if self.popup:
            super().motion(x, y)
            return
        if self.tutorial:
            self.ok_button.set_hover(self.ok_button.contains(x, y))
            self.c.configure(cursor="hand2" if self.ok_button.hover else "")
            return
        if self.workspace.drag or self.workspace.pending:
            self.workspace.motion(x, y)
            self.c.configure(cursor="fleur")
            return
        super().motion(x, y)
        if not self.button_at(x, y):
            self.c.configure(cursor=self.workspace.cursor_at(x, y))

    def release(self, x, y):
        if not self.tutorial and not self.popup:
            self.workspace.release(x, y)

    def right_click(self, x, y):
        if not self.tutorial and not self.popup:
            self.workspace.right_click(x, y)

    def wheel(self, x, y, direction):
        if not self.tutorial and not self.popup:
            self.workspace.wheel(x, y, direction)

    def back(self):
        self.app.open_levels()

    def _program_changed(self):
        # Program değiştiyse yarım kalan çalıştırma geçersizdir.
        if self.state == "done":
            self.state = "idle"


# ==========================================================================
class WinScreen(Screen):
    def __init__(self, app, level, stars, used, steps, saved=True):
        super().__init__(app)
        self.level, self.stars, self.used, self.steps = level, stars, used, steps
        self.saved = saved
        self.revealed = False

    def build(self, w, h):
        self.background()
        cw, ch = px(600), px(440)
        x, y = (w - cw) / 2, (h - ch) / 2
        cx = w / 2
        self.popup_frame(x, y, cw, ch)
        self.hang_lanterns([(lx, h * drop) for lx, drop in
                            ((x - px(70), 0.20), (x + cw + px(70), 0.30))
                            if px(31) <= lx <= w - px(31)])
        last = self.level.number == len(LEVELS)
        self.c.create_text(cx, y + px(52), fill=SAFFRON, font=title_font(32),
                           text="Tebrikler, oyunu bitirdin!" if last else "Başardın!")
        self.star_items = []
        for i, size in enumerate((72, 104, 72)):
            sx, sy = cx + (i - 1) * px(102), y + px(140 if i == 1 else 150)
            shown = self.revealed and i < self.stars
            item = self.c.create_image(sx, sy, image=star_image(px(size), shown, shown))
            self.star_items.append((item, px(size)))
        if self.stars == 3:
            note = f"{self.used} blokla çözdün. Harika bir program!"
        else:
            note = (f"{self.used} blok kullandın. "
                    f"{self.level.par} blokla 3 yıldız alabilirsin!")
        if not self.saved:
            note = "İlerleme kaydedilemedi (klasöre yazma izni yok)."
        self.text(cx, y + px(232), note, 15, MUTED)
        self.c.create_image(cx - px(136), y + px(280), image=coin_image(px(22)))
        for dx, value, label in ((-105, self.level.coin_count, "altın"), (0, self.used, "blok"),
                                 (105, self.steps, "adım")):
            self.text(cx + px(dx), y + px(280), str(value), 26, bold=True)
            self.text(cx + px(dx), y + px(306), label, 12, MUTED)

        number = self.level.number
        specs = [("Tekrar", lambda: self.app.open_level(number), "normal", "reset", 112),
                 ("Ana Menü", self.app.open_menu, "normal", "home", 128),
                 ("Bölümler", self.app.open_levels, "normal", "grid", 128)]
        if last:
            specs[1] = ("Ana Menü", self.app.open_menu, "primary", "home", 150)
        else:
            specs.append(("Sonraki Bölüm", lambda: self.app.open_level(number + 1),
                          "primary", "next", 162))
        gap = px(10)
        total = sum(px(s[4]) for s in specs) + gap * (len(specs) - 1)
        left = cx - total / 2
        for label, command, style, icon, width in specs:
            self.button((left, y + ch - px(84), px(width), px(50)), label, command,
                        style, icon, 13)
            left += px(width) + gap

    def start(self):
        self.app.particles.confetti(self.w, self.h, 140)
        for i in range(self.stars):
            self._pop(i, 0.25 + 0.32 * i)
        self.anim.add_ticker("lanterns", lambda _dt, now: self.swing_lanterns(now),
                             tag="screen")
        self.anim.tween(1.4, done=lambda: setattr(self, "revealed", True), tag="screen")

    def _pop(self, index, delay):
        def update(p):
            item, size = self.star_items[index]
            current = max(8, int(size * p) // 4 * 4)
            self.c.itemconfigure(item, image=star_image(current, True, True))

        self.anim.tween(0.45, update, ease=ease_out_back, tag="screen", delay=delay)

    def back(self):
        self.app.open_levels()


# ==========================================================================
# UYGULAMA
# ==========================================================================
class App:
    def __init__(self, root: tk.Tk, unlock_all: bool = False):
        self.root = root
        choose_scale(root)
        root.title(GAME_NAME)
        root.configure(bg=BG)
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
        width = min(px(1280), screen_w - 40)
        height = min(px(800), screen_h - 100)
        root.geometry(f"{width}x{height}+{(screen_w - width) // 2}+{max(0, (screen_h - height) // 3)}")
        root.minsize(min(px(1040), screen_w - 40), min(px(660), screen_h - 100))

        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.anim = Animator(root)
        self.particles = Particles(self.canvas, self.anim)
        self.progress = Progress(unlock_all=unlock_all)
        self.programs: dict = {}         # bölüm başına yazılan program
        self.speed = 1
        self.screen = None
        self.transitioning = False
        self.show_fps = False
        self._resize_job = None
        self._size = (width, height)
        self._bind()
        root.update_idletasks()
        root.update()
        self._size = (self.canvas.winfo_width(), self.canvas.winfo_height())
        self.show(MenuScreen(self), animate=False)
        self.anim.add_ticker("fps", self._draw_fps, tag="app")

    # ----- ekran yönetimi --------------------------------------------------
    def show(self, screen, direction=1, animate=True):
        if self.transitioning:
            return
        canvas = self.canvas
        old = self.screen
        if old:
            old.stop()
        self.particles.clear()
        canvas.configure(cursor="")
        canvas.delete("drag")
        canvas.addtag_all("old")
        self.screen = screen
        width, height = self._size
        screen.draw(width, height)
        if not (old and animate):
            canvas.delete("old")
            screen.start()
            return
        # Kayma geçişi: eski ekran çıkarken yenisi içeri girer.
        canvas.addtag_all("new")
        canvas.dtag("old", "new")
        canvas.move("new", direction * width, 0)
        self.transitioning = True
        moved = [0]

        def update(p):
            target = int(round(width * p))
            step = -direction * (target - moved[0])
            moved[0] = target
            canvas.move("old", step, 0)
            canvas.move("new", step, 0)

        def done():
            canvas.delete("old")
            canvas.dtag("new", "new")
            self.transitioning = False
            screen.start()
            if (canvas.winfo_width(), canvas.winfo_height()) != self._size:
                self._apply_resize()

        self.anim.tween(0.36, update, done, ease_in_out, tag="transition")

    def open_menu(self):
        self.show(MenuScreen(self), direction=-1)

    def open_levels(self):
        back = isinstance(self.screen, (GameScreen, WinScreen))
        self.show(LevelsScreen(self), direction=-1 if back else 1)

    def open_level(self, number):
        if 1 <= number <= len(LEVELS) and self.progress.is_unlocked(number):
            self.show(GameScreen(self, LEVELS[number - 1]))

    def quit(self):
        self.root.destroy()

    # ----- olaylar ---------------------------------------------------------
    def _bind(self):
        c = self.canvas
        c.bind("<ButtonPress-1>", lambda e: self._send("press", e.x, e.y))
        c.bind("<B1-Motion>", lambda e: self._send("motion", e.x, e.y))
        c.bind("<Motion>", lambda e: self._send("motion", e.x, e.y))
        c.bind("<ButtonRelease-1>", lambda e: self._send("release", e.x, e.y))
        right = "<ButtonPress-2>" if sys.platform == "darwin" else "<ButtonPress-3>"
        c.bind(right, lambda e: self._send("right_click", e.x, e.y))
        c.bind("<MouseWheel>",
               lambda e: self._send("wheel", e.x, e.y, 1 if e.delta > 0 else -1))
        c.bind("<Button-4>", lambda e: self._send("wheel", e.x, e.y, 1))
        c.bind("<Button-5>", lambda e: self._send("wheel", e.x, e.y, -1))
        c.bind("<Configure>", self._on_configure)
        self.root.bind("<Escape>", lambda e: self._send("escape"))
        self.root.bind("<F3>", lambda e: setattr(self, "show_fps", not self.show_fps))

    def _send(self, name, *args):
        if self.screen and not self.transitioning:
            getattr(self.screen, name)(*args)

    def _on_configure(self, _event):
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(80, self._apply_resize)

    def _apply_resize(self):
        self._resize_job = None
        size = (self.canvas.winfo_width(), self.canvas.winfo_height())
        if not self.screen or self.transitioning or size == self._size:
            return
        self._size = size
        self.particles.clear()
        self.canvas.delete("all")
        clear_cache()
        self.screen.draw(*size)

    def _draw_fps(self, _dt, now):
        self.canvas.delete("fps")
        if self.show_fps:
            self.canvas.create_text(self._size[0] - 8, self._size[1] - 4, anchor="se",
                                    text=f"{self.anim.fps:.0f} FPS", fill=MUTED,
                                    font=ui_font(11), tags="fps")


def main():
    if "--kontrol" in sys.argv:      # 10 labirentin çözülebildiğini doğrular
        raise SystemExit(0 if verify() else 1)
    prepare_windows()
    root = tk.Tk()
    App(root, unlock_all="--test" in sys.argv)
    root.mainloop()


if __name__ == "__main__":
    main()
