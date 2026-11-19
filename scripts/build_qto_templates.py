"""Build blank, traceable construction quantity and cost templates.

This module deliberately contains no Korean standard unit prices, labour rates,
overhead rates, or design criteria.  Those values must be entered from the
applicable official source in the Price_Master sheet before an estimate is used.
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

NAVY = "1F4E78"
BLUE = "D9EAF7"
YELLOW = "FFF2CC"
GREY = "D9E1F2"
WHITE = "FFFFFF"

WORK_TYPES = [
    ("평균단면 토적", "AVG_END_AREA"),
    ("터파기", "EXCAVATION"),
    ("되메우기", "BACKFILL"),
    ("잔토", "SPOIL"),
    ("콘크리트", "CONCRETE"),
    ("거푸집", "FORMWORK"),
    ("철근", "REBAR"),
    ("흄관", "HUME_PIPE"),
    ("집수정", "CATCH_BASIN"),
]

OUTPUT_NAMES = {
    "quantity": "수량산출서_템플릿.xlsx",
    "cost": "공사원가계산서_템플릿.xlsx",
    "detail": "내역서_템플릿.xlsx",
}


def formula_metrics(formula: str) -> dict[str, int | bool]:
    """Count parentheses outside Excel quoted strings, including doubled quotes."""
    depth = 0
    minimum = 0
    in_string = False
    index = 0
    while index < len(formula):
        char = formula[index]
        if char == '"':
            if in_string and index + 1 < len(formula) and formula[index + 1] == '"':
                index += 2
                continue
            in_string = not in_string
        elif not in_string and char == "(":
            depth += 1
        elif not in_string and char == ")":
            depth -= 1
            minimum = min(minimum, depth)
        index += 1
    return {"depth": depth, "minimum": minimum, "balanced": depth == 0 and minimum >= 0 and not in_string}


def _refuse_existing(path: Path) -> None:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing output: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)


def style_sheet(ws, widths: dict[int, int]) -> None:
    ws.freeze_panes = "A2"
    ws.sheet_view.showGridLines = False
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.font = Font(color=WHITE, bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32


def add_table(ws, name: str, ref: str) -> None:
    table = Table(displayName=name, ref=ref)
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    ws.add_table(table)


def protect_with_inputs_unlocked(ws, input_columns: list[int], start: int, end: int) -> None:
    for row in range(start, end + 1):
        for col in input_columns:
            cell = ws.cell(row, col)
            cell.fill = PatternFill("solid", fgColor=YELLOW)
            cell.protection = Protection(locked=False)
    ws.protection.sheet = True
    ws.protection.enableSelectUnlockedCells = True
    ws.protection.enableSelectLockedCells = True


def new_book() -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    wb.calculation.calcMode = "auto"
    return wb


def build_quantity(path: Path) -> None:
    _refuse_existing(path)
    wb = new_book()
    inp = wb.create_sheet("입력")
    calc = wb.create_sheet("계산")
    summary = wb.create_sheet("집계")
    detail = wb.create_sheet("내역")
    trace = wb.create_sheet("산출근거")

    inp.append(["행번호", "공종", "품명", "규격", "연장(m)", "폭(m)", "깊이/높이(m)", "시점 단면(m²)", "종점 단면(m²)", "개소", "단위중량(kg/m³)", "형상계수", "입력 출처/도면", "입력일", "비고"])
    for r in range(2, 102):
        inp.cell(r, 1, r - 1)
        inp.cell(r, 2, "")
        inp.cell(r, 12, 1)
    style_sheet(inp, {1: 9, 2: 18, 3: 18, 4: 16, 5: 12, 6: 12, 7: 15, 8: 15, 9: 15, 10: 10, 11: 17, 12: 12, 13: 30, 14: 14, 15: 22})
    add_table(inp, "InputTable", "A1:O101")
    protect_with_inputs_unlocked(inp, list(range(2, 16)), 2, 101)

    calc.append(["행번호", "공종", "품명", "규격", "수량", "단위", "계산식", "산출근거", "입력완결성"])
    for r in range(2, 102):
        ir = r
        calc.cell(r, 1, f"=입력!A{ir}")
        calc.cell(r, 2, f"=입력!B{ir}")
        calc.cell(r, 3, f"=입력!C{ir}")
        calc.cell(r, 4, f"=입력!D{ir}")
        # Blank output until every input required for that work type exists.
        formula = (
            f'=IF(OR(B{r}="",입력!M{ir}=""),"",'
            f'IF(B{r}="평균단면 토적",IF(COUNT(입력!E{ir},입력!H{ir},입력!I{ir})=3,입력!E{ir}*(입력!H{ir}+입력!I{ir})/2,""),'
            f'IF(OR(B{r}="터파기",B{r}="되메우기",B{r}="잔토",B{r}="콘크리트"),IF(COUNT(입력!E{ir},입력!F{ir},입력!G{ir})=3,입력!E{ir}*입력!F{ir}*입력!G{ir}*IF(입력!J{ir}="",1,입력!J{ir})*입력!L{ir},""),'
            f'IF(B{r}="거푸집",IF(COUNT(입력!E{ir},입력!G{ir})=2,입력!E{ir}*입력!G{ir}*IF(입력!J{ir}="",1,입력!J{ir})*입력!L{ir},""),'
            f'IF(B{r}="철근",IF(COUNT(입력!E{ir},입력!F{ir},입력!G{ir},입력!K{ir})=4,입력!E{ir}*입력!F{ir}*입력!G{ir}*입력!K{ir}*IF(입력!J{ir}="",1,입력!J{ir})*입력!L{ir},""),'
            f'IF(B{r}="흄관",IF(COUNT(입력!E{ir})=1,입력!E{ir}*IF(입력!J{ir}="",1,입력!J{ir})*입력!L{ir},""),'
            f'IF(B{r}="집수정",IF(COUNT(입력!J{ir})=1,입력!J{ir},""),"")))))))'
        )
        calc.cell(r, 5, formula)
        calc.cell(r, 6, f'=IF(B{r}="", "", IF(B{r}="거푸집","m²",IF(B{r}="철근","kg",IF(B{r}="흄관","m",IF(B{r}="집수정","개","m³")))))')
        calc.cell(r, 7, f'=IF(B{r}="평균단면 토적","L×(A1+A2)/2",IF(OR(B{r}="터파기",B{r}="되메우기",B{r}="잔토",B{r}="콘크리트"),"L×B×H×형상계수",IF(B{r}="거푸집","L×H×형상계수",IF(B{r}="철근","L×B×H×단위중량×형상계수",IF(B{r}="흄관","L×형상계수",IF(B{r}="집수정","개소×형상계수",""))))))')
        calc.cell(r, 8, f'=IF(B{r}="","", "입력 "&입력!A{ir}&" | "&입력!M{ir}&" | "&G{r})')
        calc.cell(r, 9, f'=IF(B{r}="","",IF(E{r}="","확인 필요","완결"))')
    style_sheet(calc, {1: 9, 2: 18, 3: 18, 4: 16, 5: 14, 6: 10, 7: 29, 8: 48, 9: 14})
    add_table(calc, "CalculationTable", "A1:I101")
    calc.protection.sheet = True

    summary.append(["공종", "단위", "총수량", "근거 행 수", "상태"])
    for r, (work_type, _) in enumerate(WORK_TYPES, 2):
        summary.cell(r, 1, work_type)
        summary.cell(r, 2, f'=IF(A{r}="거푸집","m²",IF(A{r}="철근","kg",IF(A{r}="흄관","m",IF(A{r}="집수정","개","m³"))))')
        summary.cell(r, 3, f'=IF(COUNTIF(계산!B$2:B$101,A{r})=0,"",IF(COUNTIFS(계산!B$2:B$101,A{r},계산!I$2:I$101,"확인 필요")>0,"",SUMIF(계산!B$2:B$101,A{r},계산!E$2:E$101)))')
        summary.cell(r, 4, f'=COUNTIF(계산!B$2:B$101,A{r})')
        summary.cell(r, 5, f'=IF(D{r}=0,"입력 없음",IF(C{r}="","확인 필요","집계"))')
    style_sheet(summary, {1: 20, 2: 12, 3: 18, 4: 14, 5: 14})
    add_table(summary, "SummaryTable", "A1:E10")
    summary.protection.sheet = True

    detail.append(["행번호", "공종", "품명", "규격", "수량", "단위", "단가코드", "단가", "금액", "단가 출처 URL", "단가 기준일", "대조 상태", "산출근거"])
    for r in range(2, 102):
        detail.cell(r, 1, f"=계산!A{r}")
        detail.cell(r, 2, f"=계산!B{r}")
        detail.cell(r, 3, f"=계산!C{r}")
        detail.cell(r, 4, f"=계산!D{r}")
        detail.cell(r, 5, f"=계산!E{r}")
        detail.cell(r, 6, f"=계산!F{r}")
        detail.cell(r, 7, "")
        detail.cell(r, 8, f'=IF(G{r}="","",IF(COUNTIF(Price_Master!A$2:A$501,G{r})<>1,"",IF(COUNTIFS(Price_Master!A$2:A$501,G{r},Price_Master!F$2:F$501,"<>")=0,"",IF(NOT(ISNUMBER(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,6,FALSE),""))),"",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,13,FALSE),FALSE)<>TRUE,"",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,5,FALSE),"")<>F{r},"",VLOOKUP(G{r},Price_Master!A$2:P$501,6,FALSE)))))))')
        detail.cell(r, 9, f'=IF(OR(E{r}="",H{r}=""),"",E{r}*H{r})')
        detail.cell(r, 10, f'=IF(G{r}="","",IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,8,FALSE),""))')
        detail.cell(r, 11, f'=IF(G{r}="","",IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,10,FALSE),""))')
        detail.cell(r, 12, f'=IF(E{r}="","",IF(G{r}="","단가 코드 필요",IF(COUNTIF(Price_Master!A$2:A$501,G{r})=0,"단가 미등록",IF(COUNTIF(Price_Master!A$2:A$501,G{r})>1,"단가 중복",IF(COUNTIFS(Price_Master!A$2:A$501,G{r},Price_Master!F$2:F$501,"<>")=0,"단가 공란",IF(NOT(ISNUMBER(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,6,FALSE),""))),"단가 숫자 아님",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,13,FALSE),FALSE)<>TRUE,"단가 미검증",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,5,FALSE),"")<>F{r},"단위 다름",IF(H{r}="","단가 확인 필요","대조")))))))))')
        detail.cell(r, 13, f"=계산!H{r}")
    style_sheet(detail, {1: 9, 2: 18, 3: 18, 4: 16, 5: 14, 6: 10, 7: 18, 8: 15, 9: 16, 10: 44, 11: 14, 12: 16, 13: 48})
    add_table(detail, "QuantityDetailTable", "A1:M101")
    protect_with_inputs_unlocked(detail, [7], 2, 101)

    trace.append(["항목", "내용"])
    rows = [
        ("템플릿 목적", "수량산출 입력 → 계산 → 집계 → 단가 조인 내역의 4층 구조"),
        ("단가 데이터", "Price_Master 시트에 공식 출처·기준일·단가코드를 기입한 후 조인. 빈 단가는 0으로 처리하지 않음."),
        ("단가 조인 전제", "단가코드가 정확히 1건이고 단가가 숫자이며 검증 여부가 TRUE이고 수량 단위와 단가 단위가 같은 경우에만 조인한다."),
        ("검증 여부 의미", "TRUE/FALSE는 입력 메타데이터이며 출처의 진위·최신성을 자체 인증하지 않는다."),
        ("시트 보호", "잠금은 실수로 수식을 덮어쓰는 일을 줄이는 편집 보조 기능이며 암호화나 보안 통제가 아니다."),
        ("검토 유의", "계산식은 초안이다. 설계도서, 적용 기준, 시방서와 실무자가 검토·확정해야 한다."),
        ("생성일", str(date.today())),
    ]
    for row in rows:
        trace.append(row)
    style_sheet(trace, {1: 20, 2: 100})
    trace.protection.sheet = True
    add_price_master(wb)
    wb.save(path)


def add_price_master(wb: Workbook) -> None:
    ws = wb.create_sheet("Price_Master")
    ws.append(["단가코드", "구분", "품명", "규격", "단위", "단가(원/단위)", "통화", "공식 출처 URL", "source_sha256", "기준일", "버전", "검색일", "검증 여부(TRUE/FALSE)", "발행기관", "공고/문서번호", "비고"])
    for _ in range(2, 502):
        ws.append([""] * 16)
    style_sheet(ws, {1: 18, 2: 16, 3: 24, 4: 22, 5: 10, 6: 18, 7: 10, 8: 46, 9: 68, 10: 14, 11: 15, 12: 14, 13: 18, 14: 20, 15: 22, 16: 30})
    add_table(ws, "PriceMasterTable", "A1:P501")
    protect_with_inputs_unlocked(ws, list(range(1, 17)), 2, 501)


def build_cost(path: Path) -> None:
    _refuse_existing(path)
    wb = new_book()
    inp = wb.create_sheet("입력")
    calc = wb.create_sheet("계산")
    summary = wb.create_sheet("집계")
    detail = wb.create_sheet("내역")
    rates = wb.create_sheet("제비율")
    price = wb.create_sheet("Price_Master")
    limits = wb.create_sheet("모델한계")
    inp.append(["항목코드", "공종", "품명", "규격", "수량", "단위", "단가코드", "수량 출처", "비고"])
    for _ in range(2, 102): inp.append([""] * 9)
    style_sheet(inp, {1: 16, 2: 18, 3: 22, 4: 20, 5: 14, 6: 10, 7: 18, 8: 36, 9: 26})
    add_table(inp, "CostInputTable", "A1:I101")
    protect_with_inputs_unlocked(inp, list(range(1, 10)), 2, 101)
    calc.append(["항목코드", "공종", "품명", "규격", "수량", "단위", "단가코드", "단가", "직접공사비", "단가 출처", "상태"])
    for r in range(2, 102):
        calc.cell(r, 1, f"=입력!A{r}"); calc.cell(r, 2, f"=입력!B{r}"); calc.cell(r, 3, f"=입력!C{r}"); calc.cell(r, 4, f"=입력!D{r}")
        calc.cell(r, 5, f"=입력!E{r}"); calc.cell(r, 6, f"=입력!F{r}"); calc.cell(r, 7, f"=입력!G{r}")
        calc.cell(r, 8, f'=IF(G{r}="","",IF(COUNTIF(Price_Master!A$2:A$501,G{r})<>1,"",IF(COUNTIFS(Price_Master!A$2:A$501,G{r},Price_Master!F$2:F$501,"<>")=0,"",IF(NOT(ISNUMBER(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,6,FALSE),""))),"",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,13,FALSE),FALSE)<>TRUE,"",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,5,FALSE),"")<>F{r},"",VLOOKUP(G{r},Price_Master!A$2:P$501,6,FALSE)))))))')
        calc.cell(r, 9, f'=IF(OR(E{r}="",H{r}=""),"",E{r}*H{r})')
        calc.cell(r, 10, f'=IF(G{r}="","",IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,8,FALSE),""))')
        calc.cell(r, 11, f'=IF(A{r}="","",IF(E{r}="","수량 필요",IF(G{r}="","단가 코드 필요",IF(COUNTIF(Price_Master!A$2:A$501,G{r})=0,"단가 미등록",IF(COUNTIF(Price_Master!A$2:A$501,G{r})>1,"단가 중복",IF(COUNTIFS(Price_Master!A$2:A$501,G{r},Price_Master!F$2:F$501,"<>")=0,"단가 공란",IF(NOT(ISNUMBER(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,6,FALSE),""))),"단가 숫자 아님",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,13,FALSE),FALSE)<>TRUE,"단가 미검증",IF(IFERROR(VLOOKUP(G{r},Price_Master!A$2:P$501,5,FALSE),"")<>F{r},"단위 다름",IF(H{r}="","단가 확인 필요","대조"))))))))))')
    style_sheet(calc, {1: 16, 2: 18, 3: 22, 4: 20, 5: 14, 6: 10, 7: 18, 8: 16, 9: 18, 10: 48, 11: 16})
    add_table(calc, "CostCalculationTable", "A1:K101"); calc.protection.sheet = True
    summary.append(["구분", "금액(원)", "계산 근거", "상태"])
    summary_rows = [("직접공사비", '=IF(COUNTIF(계산!A2:A101,"<>")=0,"",IF(COUNTIFS(계산!A2:A101,"<>",계산!K2:K101,"<>대조")>0,"",SUM(계산!I2:I101)))', "모든 활성 내역 단가 대조 후 합계"),
                    ("간접비 합계", '=IF(COUNTIF(내역!A2:A101,"<>")=0,"",IF(COUNTIFS(내역!A2:A101,"<>",내역!X2:X101,"<>대조")>0,"",SUM(내역!U2:U101)))', "모든 활성 제비율 대조 후 합계"),
                    ("공사원가", '=IF(OR(B2="",B3=""),"",B2+B3)', "직접공사비 + 간접비")]
    for r, row in enumerate(summary_rows, 2):
        summary.cell(r, 1, row[0]); summary.cell(r, 2, row[1]); summary.cell(r, 3, row[2]); summary.cell(r, 4, f'=IF(B{r}="","확인 필요","집계")')
    style_sheet(summary, {1: 22, 2: 20, 3: 36, 4: 16}); add_table(summary, "CostSummaryTable", "A1:D4"); summary.protection.sheet = True
    detail.append(["비목코드", "제비율 코드", "산정기초 코드", "직접노무비 기초액", "직접노무비 출처", "재료비+노무비 기초액", "재료비+노무비 출처", "재료비+노무비+경비 기초액", "재료비+노무비+경비 출처", "노무비+경비+일반관리비 기초액", "노무비+경비+일반관리비 출처", "기준일 이벤트", "기준일", "공종", "금액기준 종류", "금액기준 값", "공사기간(일)", "적용 승인(TRUE/FALSE)", "적용률", "산정기초금액", "간접비", "공식 출처 URL", "source_sha256", "상태"])
    for r in range(2, 102):
        detail.cell(r, 1, "")
        rate = lambda col: f'IFERROR(VLOOKUP(B{r},제비율!A$2:O$101,{col},FALSE),"")'
        detail.cell(r, 19, f'=IF(B{r}="","",IF(COUNTIF(제비율!A$2:A$101,B{r})<>1,"",IF(COUNTIFS(제비율!A$2:A$101,B{r},제비율!C$2:C$101,"<>")<>1,"",IF(NOT(ISNUMBER({rate(3)})),"",{rate(3)}))))')
        detail.cell(r, 20, f'=IF(C{r}="직접노무비",IF(ISNUMBER(D{r}),D{r},""),IF(C{r}="재료비+노무비",IF(ISNUMBER(F{r}),F{r},""),IF(C{r}="재료비+노무비+경비",IF(ISNUMBER(H{r}),H{r},""),IF(C{r}="노무비+경비+일반관리비",IF(ISNUMBER(J{r}),J{r},""),""))))')
        detail.cell(r, 21, f'=IF(X{r}="대조",T{r}*S{r},"")')
        detail.cell(r, 22, f'=IF(B{r}="","",{rate(4)})')
        detail.cell(r, 23, f'=IF(B{r}="","",{rate(5)})')
        checks = [
            (f'B{r}=""', '제비율 코드 필요'), (f'COUNTIF(제비율!A$2:A$101,B{r})=0', '제비율 미등록'),
            (f'COUNTIF(제비율!A$2:A$101,B{r})>1', '제비율 중복'), (f'NOT(ISNUMBER(S{r}))', '제비율 숫자 아님'),
            (f'NOT(OR(C{r}="직접노무비",C{r}="재료비+노무비",C{r}="재료비+노무비+경비",C{r}="노무비+경비+일반관리비"))', '산정기초 미지원'),
            (f'COUNTIFS(제비율!A$2:A$101,B{r},제비율!B$2:B$101,"<>")<>1', '산정기초 원문 누락'),
            (f'{rate(2)}<>C{r}', '산정기초 다름'), (f'T{r}=""', '산정기초 금액 필요'),
            (f'IF(C{r}="직접노무비",E{r}="",IF(C{r}="재료비+노무비",G{r}="",IF(C{r}="재료비+노무비+경비",I{r}="",K{r}="")))', '산정기초 출처 필요'),
            (f'OR(COUNTIFS(제비율!A$2:A$101,B{r},제비율!D$2:D$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!E$2:E$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!N$2:N$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!O$2:O$101,"<>")<>1)', '제비율 출처 누락'),
            (f'OR(L{r}="",NOT(ISNUMBER(M{r})),N{r}="")', '적용조건 입력 누락'),
            (f'OR(COUNTIFS(제비율!A$2:A$101,B{r},제비율!F$2:F$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!G$2:G$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!H$2:H$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!I$2:I$101,"<>")<>1,NOT(ISNUMBER({rate(7)})))', '적용조건 원문 누락'),
            (f'OR(L{r}<>{rate(6)},M{r}<{rate(7)},N{r}<>{rate(8)})', '기준일/공종 조건 다름'),
            (f'IF({rate(9)}="해당없음",OR(O{r}<>"해당없음",P{r}<>""),OR(O{r}<>{rate(9)},NOT(ISNUMBER(P{r})),COUNTIFS(제비율!A$2:A$101,B{r},제비율!J$2:J$101,"<>")<>1,NOT(ISNUMBER({rate(10)})),P{r}<{rate(10)},IF({rate(11)}="상한없음",FALSE,OR(COUNTIFS(제비율!A$2:A$101,B{r},제비율!K$2:K$101,"<>")<>1,NOT(ISNUMBER({rate(11)})),{rate(10)}>={rate(11)},P{r}>={rate(11)}))))', '금액 조건 다름/누락'),
            (f'IF(AND({rate(12)}="해당없음",{rate(13)}="해당없음"),Q{r}<>"",OR(COUNTIFS(제비율!A$2:A$101,B{r},제비율!L$2:L$101,"<>")<>1,COUNTIFS(제비율!A$2:A$101,B{r},제비율!M$2:M$101,"<>")<>1,NOT(ISNUMBER(Q{r})),NOT(ISNUMBER({rate(12)})),NOT(ISNUMBER({rate(13)})),{rate(12)}>{rate(13)},Q{r}<{rate(12)},Q{r}>{rate(13)}))', '기간 조건 다름/누락'),
            (f'R{r}<>TRUE', '적용 승인 미확인'),
        ]
        status = '"대조"'
        for condition, message in reversed(checks):
            status = f'IF({condition},"{message}",{status})'
        detail.cell(r, 24, f'=IF(A{r}="","",{status})')
    style_sheet(detail, {1: 16, 2: 18, 3: 28, 4: 18, 5: 30, 6: 22, 7: 30, 8: 25, 9: 30, 10: 30, 11: 30, 12: 18, 13: 14, 14: 18, 15: 18, 16: 18, 17: 18, 18: 22, 19: 14, 20: 18, 21: 18, 22: 48, 23: 68, 24: 24})
    add_table(detail, "OverheadDetailTable", "A1:X101"); protect_with_inputs_unlocked(detail, list(range(1, 19)), 2, 101)
    rates.append(["제비율 코드", "산정기초 코드", "적용률(소수)", "공식 출처 URL", "source_sha256", "기준일 이벤트", "적용일", "공종", "금액기준 종류", "금액 하한(포함)", "금액 상한(미포함)", "기간 하한(포함,일)", "기간 상한(포함,일)", "발행기관", "공고/문서번호"])
    for _ in range(2, 102): rates.append([""] * 15)
    style_sheet(rates, {1: 18, 2: 28, 3: 16, 4: 48, 5: 68, 6: 18, 7: 14, 8: 18, 9: 18, 10: 20, 11: 20, 12: 20, 13: 20, 14: 20, 15: 24})
    add_table(rates, "OverheadRateTable", "A1:O101"); protect_with_inputs_unlocked(rates, list(range(1, 16)), 2, 101)
    price.append(["단가코드", "구분", "품명", "규격", "단위", "단가(원/단위)", "통화", "공식 출처 URL", "source_sha256", "기준일", "버전", "검색일", "검증 여부(TRUE/FALSE)", "발행기관", "공고/문서번호", "비고"])
    for _ in range(2, 502): price.append([""] * 16)
    style_sheet(price, {1: 18, 2: 16, 3: 24, 4: 22, 5: 10, 6: 18, 7: 10, 8: 46, 9: 68, 10: 14, 11: 15, 12: 14, 13: 18, 14: 20, 15: 22, 16: 30})
    add_table(price, "CostPriceMasterTable", "A1:P501"); protect_with_inputs_unlocked(price, list(range(1, 17)), 2, 501)
    limits.append(["항목", "내용"])
    limits.append(["단가 조인", "코드 1건, 숫자 단가, 검증 여부 TRUE, 수량·단가 단위 일치가 모두 충족되어야 한다."])
    limits.append(["검증 여부", "TRUE/FALSE는 입력 메타데이터이며 출처의 진위·최신성을 자체 인증하지 않는다."])
    limits.append(["제비율", "사용자가 원문에서 확정한 네 산정기초 금액 중 코드와 일치하는 금액만 적용률과 곱한다. 기초 구성은 템플릿이 추론하거나 합산하지 않는다."])
    limits.append(["적용조건", "기준일 이벤트·적용일·공종·금액 구간·기간·승인 입력이 모두 맞을 때만 계산한다. 금액 상한은 미포함이며 무한 상한은 숫자 대신 '상한없음'으로 명시한다. 기간 상한은 포함이다."])
    limits.append(["승인 의미", "적용 승인 TRUE는 로컬 검토 메타데이터이며 공식 원문의 진위·현행성을 인증하지 않는다."])
    limits.append(["재계산 한계", "수식 구조를 정적으로 검증했으며 실제 Excel 재계산은 확인하지 않았다."])
    limits.append(["시트 보호", "잠금은 실수 편집 방지용이며 암호화나 보안 통제가 아니다."])
    style_sheet(limits, {1: 20, 2: 100}); limits.protection.sheet = True
    wb.save(path)


def validate(path: Path) -> None:
    wb = load_workbook(path, data_only=False)
    assert {"입력", "계산", "집계", "내역"}.issubset(wb.sheetnames)
    for ws in wb.worksheets:
        assert ws.protection.sheet, f"{path.name}: {ws.title} must be protected"
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    assert formula_metrics(cell.value)["balanced"], f"{path.name}: unbalanced formula {ws.title}!{cell.coordinate}"
    wb.close()


def create_templates(output_dir: Path) -> dict[str, Path]:
    """Create the complete blank template set in a new caller-selected directory."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    paths = {key: output_dir / name for key, name in OUTPUT_NAMES.items()}
    build_quantity(paths["quantity"])
    build_cost(paths["cost"])
    build_quantity(paths["detail"])
    for path in paths.values():
        validate(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    for path in create_templates(args.output_dir).values():
        print(f"validated: {path}")


if __name__ == "__main__":
    main()
