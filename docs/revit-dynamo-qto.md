# Revit/Dynamo 선택 요소 재료 QTO 작업사본

## Dynamo Python 노드

1. Revit에서 사용자가 요소를 명시적으로 선택한다.
2. Dynamo의 선택 노드 출력을 Python 노드 `IN[0]`에 연결한다.
3. `scripts/revit_dynamo_qto.py` 내용을 Python 노드에서 실행한다.
4. `OUT`의 `audit`와 `rows`를 검토한 뒤 필요한 경우 로컬 파일로 별도 저장한다.

노드는 `FilteredElementCollector`로 문서 전체를 열거하지 않으며 Transaction을 시작하지 않는다. 호스트 재료와 도장 재료는 각각 `material_role=host`, `material_role=paint`로 분리된다. `zero`, `missing`, `unsupported`, `invalid`, `not_applicable` 상태를 숫자 0과 구분한다.

## 검증 범위

- 합성 mock으로 명시 선택, 중복 UniqueId 거부, API 단위 변환 호출, 0/누락/미지원 구분, 호스트/도장 분리, 기존 출력 거부를 검증한다.
- Revit 2026 호스트에서 실행하지 않았으므로 실제 Dynamo/Revit 호환성과 실제 모델 결과는 `U(미확인)`이다.
- 문서 경로는 원문 대신 경로 문자열의 SHA-256만 기록한다. 이 값은 RVT 파일 내용 해시가 아니다.
- 수량 결과는 Revit API가 반환한 재료 수량의 변환값이며 설계기준 적합성이나 내역 확정값이 아니다.

## 확인한 공식 근거

- [Revit 2026 `GetMaterialIds`](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/6011352e-151b-b8ac-14cc-45970f2fe5ad.htm)
- [Revit 2026 `GetMaterialArea`](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/02417c40-bcc4-f04c-9897-cf47737e8739.htm)
- [Revit 2026 `GetMaterialVolume`](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/99b50d87-bfa6-ca67-e205-47b22cad6587.htm)
- [Revit 2026 `ConvertFromInternalUnits`](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/60c6aac3-8306-c56e-b62f-b7011b9ad7b6.htm)
- [Revit 2026 `UnitTypeId`](https://help.autodesk.com/cloudhelp/2026/ENU/Revit-API-MainReference/files/html/bc1b6454-f10a-66dc-9268-1dccbc403f78.htm)
- [Dynamo Primer: Python and Revit](https://primer2.dynamobim.org/8_coding_in_dynamo/8-3_python/2-python-revit)

개별 면적·체적 API 페이지에는 반환 단위 문구가 없어서 내부단위→SI 연결은 Revit 일반 단위 계약을 적용한 판단(C)이다. 실제 Revit 2026 fixture 단위 대조 전까지 실행 결과는 U다. 상세 검토 기록은 로컬 `_work/T17/revit-api-evidence.md`에 있으며 저장소에는 포함하지 않는다.
