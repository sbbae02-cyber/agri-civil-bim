# 시공순서 sidecar 계약

이 계약은 IFC 요소 GlobalId에 사용자가 제공한 Station 구간과 날짜 구간을 연결해 로컬 뷰어의 활성 구간 필터에 전달한다. 형상 충돌 검출, 공정 자동 생성, 안전등급 판정, 좌표 생성, 4D 시뮬레이션은 하지 않는다.

JSON의 schema 값은 agri-civil-bim/construction-sequence/v1이며, data_classification은 synthetic, approved_public, internal_local 중 하나다. coordinate_reference.status는 verified이고 reference_id가 비어 있지 않아야 한다. 좌표값이나 CRS를 추정하지 않으며, 확인되지 않으면 입력을 거절한다.

각 sequences 항목의 sequence_id는 유일해야 한다. station_start와 station_end는 유한 수이며 시작이 끝보다 크지 않다. start_date와 end_date는 ISO 날짜이고 시작이 끝보다 늦지 않다. element_guids는 중복 없는 GlobalId 배열이다. 선택적인 issues는 interference 또는 safety 종류, open/resolved/unverified 상태, 비어 있지 않은 evidence_id를 가져야 한다.

로컬 새 HTML 출력은 다음 명령으로 만든다.

    python -m scripts.ifc_viewer_export --input <local.ifc> --output <new.html> --schedule <sequence.json> --as-of 2026-01-01

as-of 날짜는 해당 날짜가 시작·종료일 사이에 포함된 요소만 표시한다. sidecar가 없으면 기존처럼 모든 메시를 표시한다. sidecar의 GlobalId가 뷰어 입력 IFC의 표현 요소와 다르면 내보내기를 거절한다.

내부 모델·도면·좌표·개인정보를 이 예시에 넣거나 외부 서비스로 전송하지 않는다. 이 계약은 간섭·안전 이슈의 사실성을 검증하지 않으며 evidence_id는 근거 연결용 식별자일 뿐이다.

## 합성 최소 예제

아래 값은 합성 예시다. `element_guids`의 `SYNTHETIC-GUID-REPLACE`는 내보낼 IFC에서 실제로 확인한 GlobalId로 반드시 교체해야 하며, 임의 생성하거나 다른 IFC의 값을 재사용하면 내보내기가 거절된다.

```json
{
  "schema": "agri-civil-bim/construction-sequence/v1",
  "data_classification": "synthetic",
  "coordinate_reference": {
    "status": "verified",
    "reference_id": "SYNTHETIC-LOCAL-REFERENCE"
  },
  "sequences": [
    {
      "sequence_id": "SYNTH-STA-000",
      "station_start": 0.0,
      "station_end": 10.0,
      "start_date": "2026-01-01",
      "end_date": "2026-01-31",
      "element_guids": ["SYNTHETIC-GUID-REPLACE"],
      "issues": [
        {
          "issue_id": "SYNTH-ISSUE-0001",
          "kind": "safety",
          "status": "unverified",
          "evidence_id": "SYNTHETIC-EVIDENCE-0001"
        }
      ]
    }
  ]
}
```

`issue_id`는 sequence별이 아니라 sidecar 전체에서 유일해야 한다. 뷰어 입력 IFC의 표현 요소 GlobalId도 전체에서 유일해야 하며, 중복 GlobalId가 있으면 sidecar가 맞더라도 내보내기를 거절한다.

Station 값에는 이 스키마에 단위 필드가 없다. 이 도구는 시작·끝의 순서만 검사하며, 물리적 거리 산출이나 단위 변환에는 사용하지 않는다. 입력자는 같은 sidecar 안에서 Station 단위를 명시한 승인된 작업 규약을 적용해야 하며, 규약이 없으면 단위를 추정하지 않는다.

