# agri-civil-bim

농업토목 BIM·수량산출·단가 검토를 위한 **범용 코드와 합성 예제만** 담는 비공개 저장소입니다.

이 저장소는 공공기관 업무의 최종 설계도서, 설계기준 정본, 원가·단가 확정값, 기관 승인 결과를 제공하지 않습니다.

## 지원 범위

| 포함 범위 | 용도 |
|---|---|
| `scripts/`의 범용 Python 유틸리티 | 명시 입력 기반 수량 계산, 단가 행 형식 검증, 설계값 비교, IFC·DXF·입찰 첨부 파싱 보조 |
| `tests/` | 위 유틸리티의 단위 테스트 |
| `examples/build-plan.json` | 합성 계획 예제 |

`scripts/build_templates.py`는 지원되는 실행 진입점이나 배포 템플릿이 아니다. 이 문서는 비공개 저장소의 코드 범위를 설명하며, 기관 승인 상태를 뜻하지 않는다.

## 현재 확인된 코드 수준의 동작 근거

- 수량 계산 테스트는 평균단면법의 명시 입력, Decimal 기반 계산, 음수·비정상값·분수 개소 거부, 명시된 거푸집 면만 계산하는 경우를 다룬다.
- 단가 마스터 테스트는 단가 행의 출처·해시·단위·통화 필수값과 중복 키를 검증한다. 이 저장소는 공식 단가나 제비율을 포함하지 않는다.
- 기준 대조 테스트는 결과를 `같음`·`다름`·`확인 불가`로 제한하며, 단위 변환을 추정하지 않는다.
- BIM·입찰 보조 테스트는 검증되지 않은 정확도 값의 `확인 불가` 처리, 설계/운영 값 분리, API 키가 없을 때 네트워크 요청을 하지 않는 경우 등을 다룬다.

위 내용은 코드·합성 입력의 로컬 검증 범위다. 실제 BIM 도구 실행, 기관 폐쇄망 실행, 공식 기준 원문 대조는 포함하지 않는다.

## 저장소에 넣지 않는 자료

- 내부 설계도서, 내역서, 지구명·좌표·점군·사진, 개인정보
- 공식 원문 PDF/XLSX/CSV, 내려받은 원문, 단가·노임·제비율·설계수치
- 로그, 캐시, 임시 작업물, 로컬 경로·환경설정·자격증명·API 키
- Excel 템플릿 산출물 및 기관 승인·검토 결과

## 설치와 테스트

`requirements.txt`의 의존성 최소 지원 버전은 아직 확인하지 않았으므로 별도 버전 고정은 추가하지 않는다.

저장소 루트에서 의존성을 설치한다.

```text
python -m pip install -r requirements.txt
```

테스트 실행 명령:

```text
python -m unittest discover -s tests -v
```

T04 통합 시 위 명령으로 92개 테스트가 통과했다. 후속 상대 root 회귀시험 2개는 변경 범위에서 별도로 통과했으며, 94개 전체를 다시 실행한 결과는 아니다. 이 결과는 코드·합성 입력의 로컬 테스트 결과이며, 실제 BIM 도구·기관 폐쇄망·공식 기준·실제 설계자료의 검증 결과는 아니다.

## 사용자 실행 시작점

아래 명령은 저장소 루트에서 실행한다. `<...>`는 사용자가 준비한 새 경로 또는 명시 입력으로 바꾸며, 출력 경로는 기존 파일·폴더와 겹치지 않게 한다. 내부 설계도서, 실단가, 원문 PDF/CSV는 이 저장소나 외부 LLM에 넣지 않는다.

### 1. 합성 QTO Excel 산출물

```text
python -X utf8 scripts/qto_integration.py --output-dir <새_비어있는_출력_폴더>
```

원가 템플릿의 `내역` 시트에는 네 산정기초(`직접노무비`, `재료비+노무비`, `재료비+노무비+경비`, `노무비+경비+일반관리비`) 중 하나와 그 기초액·출처를 명시한다. 템플릿은 기초액을 임의 합산하지 않는다. `제비율` 시트에는 적용률과 공식 URL·해시·기준일 이벤트·적용일·공종·금액/기간 조건·발행기관·문서번호를 입력하고, 상세행에서 적용 승인 `TRUE`를 명시해야 계산된다. 공란은 확인 불가로 차단하며 숫자 `0`은 명시값으로 구분한다. 금액 무한 상한은 `상한없음`으로 입력한다. 이 열 계약은 이전 템플릿과 호환되지 않아 자동 이관하지 않으며, 실제 Excel 재계산은 미검증(`U`)이다.

합성 수량·단가 입력으로 새 Excel 산출물과 정적 검증 근거를 만든다. 수식 구조·ZIP/XML·보호 설정을 검사하지만, 실제 Excel에서 열기·재계산·표시가 올바른지는 검증하지 않는다. 실제 수량과 단가는 승인된 도면·원문에서 별도 확인한다.

### 2. 설계기준 후보 검색

```text
python -X utf8 scripts/search_standard_clauses.py --input <후보_메타데이터_JSON> --query "<검색어>" --mode candidate --output <새_결과_JSON>
python -X utf8 scripts/search_standard_clauses.py --input <clauses.sqlite> --input-format sqlite --query "<검색어>" --code "<기준코드>" --mode candidate --limit 100 --output <새_결과_JSON>
```

`--input-format` 기본값은 `json`이다. SQLite 입력은 `candidates` 실테이블을 읽기 전용으로 검색하며, `match_count`는 전체 일치 수, `returned_count`는 `--limit` 이내 반환 수다. SQLite에 현행성·검증·폐지·출처·추적 메타데이터가 없으면 `certified-current` 결과는 0건이다. `candidate`는 보유 검색 후보를 찾는 기능이다. `certified-current` 모드는 입력 메타데이터의 명시 주장만 엄격히 거르며, KCSC PDF·법제처 고시의 원문 인증이나 현행성 판단을 대신하지 않는다. 기준 수치·조항은 원문과 판본을 사람이 대조한 뒤 사용한다.

### 3. 명시값 비교에서 검토 초안까지

`<비교요청_JSON>`에는 아래처럼 `design`과 `criterion`의 값·단위, 그리고 `criterion.source`의 다섯 필드를 모두 명시한다. `source.verified`는 입력 메타데이터일 뿐 원문 진위·현행성을 인증하지 않는다. 검색 메타데이터를 넣어도 기준값·단위를 추정하지 않는다.

```json
{
  "design": {"value": "<설계값>", "unit": "<단위>"},
  "criterion": {
    "value": "<승인된_기준값>",
    "unit": "<단위>",
    "source": {
      "title": "<원문_제목>",
      "url": "<원문_URL>",
      "version": "<판본>",
      "clause": "<조항>",
      "verified": true
    }
  }
}
```

```text
python -X utf8 scripts/review_workflow.py <비교요청_JSON> --rule-identifier <규칙식별자> --output-dir <새_출력_폴더>
```

출력은 `comparison`, `review`, `workflow`의 해시 연결을 남긴다. `다름`의 검토 문구는 결정론적 초안이며 적합·부적합 판정이나 설계자 검토를 대체하지 않는다.

### 4. 표준시장단가 원문 상세 export

```text
python -X utf8 scripts/data_go_market_price_adapter.py <공식_CSV_사본> --mode unverified-source-detail --output-dir <새_출력_폴더> --source-url <공식_HTTPS_URL> --source-version <원문_판본표기> --expected-sha256 <원문_SHA256_64자리> --retrieved-date <YYYY-MM-DD> --dataset-type standard_market_price
```

이 모드는 원문 10열 형식·해시를 확인하고 원문 상세와 격리 사유를 보존한다. 출력의 모든 행은 `verified=false`이며 승인 단가 master나 원가계산 결과를 만들지 않는다. 파일명·메타데이터만으로 현행 적용판을 인증하지 않으므로, 적용일·공고·원문은 담당자가 별도로 대조한다.

실제 수량·단가·설계 기준은 승인된 원문과 기관 절차에서 별도로 확인해야 한다. 입력값과 출처가 없는 경우에는 계산·판정을 확정하지 않는 방식으로 사용한다.

### 5. 명시 열 매핑 XLSX를 신규 CSV로 내보내기

```text
python -X utf8 scripts/bid_xlsx.py <로컬_XLSX> --sheet <시트명> --header-row <헤더행> --columns '{"item_code":"품목코드"}' --output <존재하지_않는_CSV>
```

입력 바이트 한 snapshot에서 행과 SHA-256을 만들며 수식을 계산하지 않는다. `source_file`, `source_sha256`, `source_sheet`, `source_row`는 예약 출력명이다. 기존 출력, 입력과 같은 출력, 예약명과 충돌하는 열 매핑을 거부한다. 이 해시는 로컬 입력 식별자이며 문서 진위나 금액·수량 의미를 인증하지 않는다.

### 6. tender·설계 정규화 CSV 대조

```text
python -X utf8 scripts/tender_review.py --tender-csv <정규화_tender_CSV> --design-csv <정규화_설계_CSV> --requirements-json <사용자_요구사항_JSON> --output-dir <존재하지_않는_출력_폴더>
```

두 CSV에는 `item_code`, `quantity`, `quantity_unit`, `amount`, `currency`와 네 provenance 필드가 필요하다. 유한 Decimal 값은 명시 단위·통화가 정확히 같을 때만 비교한다. 단위·통화가 없거나 다르면 `unverifiable_unit_or_currency`다. 요구사항의 `confirmed`는 사용자 입력 라벨이며 출처 인증 결과가 아니다.
출력 폴더가 생겼다는 사실만으로 성공을 판단하지 말고, 완료된 `manifest.json`이 있으며 그 안의 각 출력 SHA-256이 실제 파일과 일치하는지 확인한다.

### 7. GRASS·ESRI ASCII raster 후처리

```text
python -X utf8 scripts/grass_ascii_postprocess.py --dem <DEM_ASCII> --basin <BASIN_ASCII> --flow-length <FLOW_ASCII> --accumulation <ACCUMULATION_ASCII> --output <존재하지_않는_JSON>
```

격자 구조·동일 범위·NoData를 엄격히 확인하고 DEM 유효 mask를 결과에 다시 적용한다. CRS와 수평단위가 입력에서 검증되지 않으므로 면적과 설계 최장유로연장은 확정값으로 승격하지 않는다. 강우량·홍수량을 만들거나 GRASS 실행 자체를 대신하지 않는다.

### 8. 합성 IFC 유지관리 속성 연결 시연

```text
python -X utf8 scripts/maintenance_ifc.py --synthetic-input <존재하지_않는_합성_IFC> --output <존재하지_않는_출력_IFC> --inspection-date <YYYY-MM-DD> --manifest <존재하지_않는_JSON>
```

입력은 이 명령이 새로 만드는 합성 펌프 IFC만 사용한다. custom property set은 `CUSTOM_UNAPPROVED_NOT_IFC_STANDARD_OR_EMPLOYER_APPROVED`로 표시되며 상태등급은 빈 값만 허용한다. `SourceDocumentSHA256`은 기존 확인기록 연결키일 뿐 실행 시 공식 원문을 인증한 값이 아니다. 이 시연은 실제 시설 점검, 상태등급 판정, 발주자 승인 정보요구사항 구현 완료 증거가 아니다.

### 9. 계약 제한형 나라장터 입찰 API 클라이언트

`scripts/safe_bid_api.py`는 라이브러리 모듈이다. 호출자가 별도로 검증·보관한 공개 API 계약 JSON을 `Contract`에 명시하고, API 키는 `SafeBidClient.fetch(..., service_key=...)`의 메모리 인수로만 전달한다. endpoint·필드 allowlist, 7일 범위, 로컬 요청 간격, redirect 거부, 응답 JSON 형태·SHA-256 cache를 검사하며 키·요청 URL·요청값은 저장하지 않는다.

현재 시험은 합성 계약과 mocked HTTP 응답만 사용했고 실제 인증 API를 호출하지 않았다. 따라서 `api_success_verified=false`, `api_result_status=unverified_raw_response`가 정상 경계이며 실제 서비스 성공 여부는 U(미확인)다. 공식 원문 계약 파일, API 키, 응답 cache는 저장소에 넣지 않는다.

### 10. 공개 가격 source-detail 후보·승인 투영

먼저 공개 CSV를 4절 명령으로 `source-detail.csv`에 내보낸다. 후보 투영은 적용판 식별자를 담당자가 명시하되 적용일을 넣지 않는다.

```json
{
  "mode": "candidate",
  "expected_source_detail_sha256": "<source-detail_SHA256_64자리>",
  "selected_edition_id": "<담당자가_선택한_적용판_식별자>"
}
```

```text
python -X utf8 scripts/project_price_master.py --source-detail <source-detail_CSV> --approval <승인_JSON> --output-dir <존재하지_않는_출력_폴더>
```

후보 출력은 `effective_date`와 `currency`가 공란이고 `verified=false`라서 workbook 계산 입력으로 소비할 수 없다. 공표일자·파일명·검색일을 적용일로 자동 변환하지 않는다.

승인 투영에는 아래 메타데이터가 모두 필요하다.

- `mode`: `approved`
- `expected_source_detail_sha256`: source-detail snapshot SHA-256
- `selected_edition_id`: 담당자가 명시한 적용판 식별자
- `effective_date`: 별도로 확인한 `YYYY-MM-DD` 적용일
- `approved_source_rows`: 명시적으로 선택한 원문 행 번호 목록
- `approved_by`, timezone을 포함한 `approved_at`
- `currency`: `KRW`
- `confirmation_token`: `APPROVE_SELECTED_PRICE_ROWS`

승인 출력의 `verified=true`는 이 로컬 계산 투입을 사람이 승인했다는 메타데이터다. 공식 원문의 진위·현행성·계약 적용 가능성을 인증하지 않는다. 투영기는 규격·적용조건·구성비와 원문 provenance를 `source-detail-sidecar.csv`에 보존하고, 승인 JSON bytes 사본을 `approval-snapshot.json`에 해시로 연결한다. 이 승인 snapshot과 실제 source-detail·후보·master는 로컬 검토자료이며 저장소에 게시하지 않는다.

### 11. 로컬 IFC에 미승인 DEEP 속성 연결

```text
python -X utf8 -m scripts.deep_ifc_adapter --input-ifc <로컬_IFC> --records-json <로컬_레코드_JSON> --records-source-id <경로가_아닌_안전한_식별자> --element-id <명시_IFC_GlobalId> --output <존재하지_않는_출력_IFC> --manifest <존재하지_않는_JSON>
```

actual-input 모드는 레코드 파일 bytes를 한 번만 고정하고 동일 bytes의 SHA-256과 길이를 manifest에 연결한다. direct API도 provenance가 결속된 `FrozenRecords`만 받으며, 레코드 원문이나 절대경로는 manifest에 자동 기록하지 않는다. 사용자정의 Pset은 공식 IFC 표준이나 발주자 승인 속성으로 승격하지 않는다. 현재 합성시험은 명시 GUID, 재귀 `IfcLocalPlacement`, 문자열 속성과 공란 U의 왕복만 확인했다. 실제 기관 IFC, 다른 배치 유형, 형상·공간구조·CRS·설비관계 전체 보존과 기관 승인 적합성은 U(미확인)다.

### 12. 명시 GUID 기반 IFC 모바일 분할

```text
python -X utf8 -m scripts.ifc_mobile_split split --input <로컬_IFC> --output <존재하지_않는_출력_IFC> --manifest <존재하지_않는_JSON> --space-id <IfcSpace_GlobalId> --element-id <요소_GlobalId>
```

`--space-id`와 `--element-id`는 필요한 GUID마다 반복한다. 출력은 사용자가 정한 십진 byte 기준 `50,000,000 bytes` 이하여야 하며, 보존할 수 없는 관계가 있으면 분할을 중단한다. 실제 대형 IFC의 성능·호환성과 모바일 뷰어에서의 열림·표시 결과는 U(미확인)다.

### 13. kordoc HWPX 표 행 순서 보존

`scripts.hwp_wrapper`와 `scripts.kordoc_probe`의 생성 명령은 `--total-row keep`을 사용해 원고의 합계 행이 표 위로 재배치되는 것을 막는다. `hwp_wrapper`는 생성 뒤 같은 HWPX에 lint를 실행한다. T33 합성 검증에서 그림 alt는 역변환 결과에 보존되지 않았고, 한글 GUI 표시·편집 결과는 `U`다.

## 이용 조건

권리와 배포 조건이 확인되지 않아 이 초안은 오픈소스 라이선스를 부여하지 않는다. 재사용·배포·수정 권한은 별도 확인이 필요하다.
