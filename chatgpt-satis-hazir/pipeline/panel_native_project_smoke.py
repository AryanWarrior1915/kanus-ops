"""Current Linux panel -> three-file project including a nontrivial JSON dataset."""
import hashlib,json,pathlib,sys
import panel_provider_project_smoke as current
import panel_project_smoke as smoke
from native_output_probe import ROW_TEXT,validate_rows,LARGE_MARKER

MARKER='KANUS_NATIVE_PROJECT_OK'
ROWS=100

def verify_project(workspace,credential):
    expected={'calculator.py','records.json','README.md'};files={}
    for path in workspace.rglob('*'):
        if path.is_symlink():raise smoke.Guard('project_symlink_rejected')
        if not path.is_file():continue
        if path.stat().st_size>1<<20:raise smoke.Guard('project_file_bounds')
        body=path.read_bytes()
        if credential.encode() in body:raise smoke.Guard('credential_persistence_detected_value_suppressed')
        if not path.relative_to(workspace).parts[0].startswith('.us-'):
            if path.name not in expected or path.parent!=workspace:raise smoke.Guard('unexpected_generated_file')
            files[path.name]=hashlib.sha256(body).hexdigest()
    if set(files)!=expected or MARKER not in (workspace/'README.md').read_text():raise smoke.Guard('project_files_not_verified')
    if not validate_rows((workspace/'records.json').read_text(),ROWS):raise smoke.Guard('generated_dataset_not_verified')
    tasks=list((workspace/'.us-tasks').glob('*.json'))
    if len(tasks)!=1 or json.loads(tasks[0].read_bytes()).get('Status')!='completed':raise smoke.Guard('panel_task_not_completed')
    return {'files_sha256':files,'semantic_test_cases':smoke.check_generated_function((workspace/'calculator.py').read_text()),'dataset_rows_verified':ROWS}

def configure():
    current.configure()
    smoke.PROMPT=('Yeni bir Python veri örneği projesi oluştur. Yalnız calculator.py, records.json ve README.md dosyalarını create_file ile öner. '
      'calculator.py yalnız def add(a, b): return a + b fonksiyonunu içersin; import, dekoratör veya üst düzey çağrı kullanma. '
      'records.json tek bir JSON nesnesi olsun: marker alanı '+LARGE_MARKER+', rows alanı tam '+str(ROWS)+' nesneden oluşsun. '
      'Her kaydın yalnız n (1 ile '+str(ROWS)+' arasında sırayla tamsayı) ve text alanı olsun. Her text şu JSON dizgesine eşit olsun: '+json.dumps(ROW_TEXT)+'. '
      'Bütün kayıtları tam yaz; atlama, kısaltma veya üç nokta kullanma. README.md içinde '+MARKER+' yazsın. '
      'Başka dosya oluşturma. Test yapılmış gibi yazma. Sistemindeki version:1 JSON işlem şemasına uy.')
    smoke.verify_project=verify_project

if __name__=='__main__':
    try:configure();smoke.run()
    except smoke.Guard as error:raise SystemExit('PANEL_PROJECT_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('PANEL_PROJECT_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('PANEL_PROJECT_BLOCKED: private details suppressed') from None
