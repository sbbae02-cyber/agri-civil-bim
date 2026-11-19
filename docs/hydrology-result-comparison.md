# K-HAS·HEC-HMS 결과의 로컬 정규화 비교

`scripts.compare_hydrology_results`는 사용자가 두 수문 도구의 결과를 UTF-8 CSV로 명시 매핑한 뒤, 같은 비교 항목을 결정론적으로 대조한다. K-HAS나 HEC-HMS의 공식·네이티브 파일 파서가 아니다. CSV 값이 원래 결과 파일의 어느 화면·표·열에서 왔는지도 이 도구가 인증하지 않는다.

## CSV 계약

헤더는 아래 순서와 이름을 사용한다.

```text
comparison_id,tool_name,tool_version,input_basis_id,input_file,input_sha256,result_file,result_sha256,result_locator,scenario_id,watershed_id,duration_value,duration_unit,metric_id,value,unit
```

- `comparison_id`: 두 CSV에서 같은 항목을 연결하는 사용자의 명시 ID
- `input_basis_id`: 두 모델이 같은 입력 조건을 나타낸다는 사용자의 명시 ID. 파일 해시가 같은지를 뜻하지 않는다.
- `input_file`, `result_file`: CSV 기준 상대경로 또는 로컬 절대경로
- `input_sha256`, `result_sha256`: 해당 파일의 64자리 SHA-256
- `result_locator`: 값이 나온 시트/셀, 표/행, 출력 시각 등 사용자가 확인한 위치 문자열. 공란이면 비교할 수 없다.
- `scenario_id`, `watershed_id`, `duration_value`, `duration_unit`, `metric_id`, `unit`: 전부 같아야 비교 가능
- `value`: base-10 유한 숫자 문자열

도구명·버전·근거 파일·해시·결과 위치·조건·단위가 비거나 조건이 다르면 `확인 불가`다. 입력 또는 결과 파일이 0 bytes여도 `확인 불가`다. 값은 동일 단위에서 `Decimal`로 정확 비교하며 허용오차, 단위 변환, 강우량, 설계값을 만들지 않는다. 해시가 선언값과 다르면 변조 가능성으로 전체 실행을 중단하며 출력 폴더를 만들지 않는다.

## 실행

출력 폴더는 존재하지 않는 새 경로여야 한다.

```powershell
python -X utf8 -m scripts.compare_hydrology_results `
  .\left-normalized.csv `
  .\right-normalized.csv `
  --output-dir .\hydrology-comparison-new
```

결과는 `hydrology-comparison.json`이며 상태는 `같음`, `다름`, `확인 불가`만 사용한다. `같음`은 제공된 정규화 값의 정확 일치일 뿐, 모델 구성·수문학적 타당성·공식 기준 적합성 인증이 아니다. 실제 K-HAS 및 HEC-HMS 버전과 네이티브 결과에 대한 실행 검증은 별도로 수행해야 한다.
