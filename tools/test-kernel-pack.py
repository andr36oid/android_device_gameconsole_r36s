#!/usr/bin/env python3
"""Kernel-only/private BOOT fixtures, never Android builds or device access."""
import importlib.util,hashlib,json,os,shutil,struct,subprocess,tempfile,unittest,zlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('pack',HERE/'kernel-pack.py');pack=importlib.util.module_from_spec(spec);spec.loader.exec_module(pack)
TOP=HERE.parents[3]
LOADER=TOP/'packages/apps/Updater/image-updater/internal/ota/kernel-loader.cmd'
# ROOT: .../src/device/gameconsole/r36s/tools -> parents[3] is src.
class Tests(unittest.TestCase):
    def test_bounds_and_corruption(self):
        raw=bytearray(8192);raw[56:60]=b'ARMd';struct.pack_into('<QQQ',raw,8,0,12288,0xa)
        gz,meta=pack.make(bytes(raw));self.assertEqual(pack.verify(gz,meta),raw)
        for changed_gz,changed_meta in [(gz[:-1],meta),(gz,meta[:-1]),(gz[:20]+bytes([gz[20]^1])+gz[21:],meta),(gz,bytes([meta[0]^1])+meta[1:])]:
            with self.assertRaises(ValueError):pack.verify(changed_gz,changed_meta)
        raw[24]=0
        with self.assertRaises(ValueError):pack.make(bytes(raw))
    def test_source_scripts(self):
        loader=LOADER.read_text();boot=HERE.parent/'BOOT'
        for p in [boot/'boot.ini-android',boot/'Experimental/R36-Ultra-X/boot.ini',boot/'Experimental/R36-Ultra-X/boot.ini-android']:
            s=p.read_text();self.assertIn(loader.strip(),s)
            self.assertEqual(s.count('if run a36_load_kernel; then'),2)
            self.assertLess(len(s.encode()),32768)
            self.assertTrue(all(len(line)<1024 for line in s.splitlines()))
            self.assertNotIn('load mmc ${bootpart} ${kernel_addr_r} Image\n',s)
            self.assertIn('recovery.txt.txt',s);self.assertIn('kernel-tweaks.txt',s);self.assertIn('ramdisk-stock.uimg',s)
            self.assertIn('emmc-test.txt',s);self.assertIn('datacard.txt',s)
            self.assertEqual(pack.script(s,loader),s)
    def test_script_and_pack_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            b=Path(temp);boot=b/'BOOT';boot.mkdir()
            s=(HERE.parent/'BOOT/boot.ini-android').read_text();(boot/'boot.ini').write_text(s);(boot/'boot.ini-android').write_text(s)
            raw=bytearray(8192);raw[56:60]=b'ARMd';struct.pack_into('<QQQ',raw,8,0,12288,0xa)
            image=b/'Image';image.write_bytes(raw);(boot/'Image').write_text('old duplicate')
            command=['python3',str(HERE/'kernel-pack.py'),'--loader',str(LOADER),str(image),str(boot)]
            subprocess.run(command,check=True,capture_output=True)
            self.assertFalse((boot/'Image').exists());self.assertEqual(pack.verify((boot/'Image.gz').read_bytes(),(boot/'Image.gz.meta').read_bytes()),raw)
            broken=boot/'Experimental/Test/boot.ini';broken.parent.mkdir(parents=True);broken.write_text('old raw-only script')
            before=(boot/'Image.gz').read_bytes()
            self.assertNotEqual(subprocess.run(command,capture_output=True).returncode,0)
            self.assertEqual((boot/'Image.gz').read_bytes(),before)
    def test_four_real_artifacts(self):
        source={
          '419-g2':'/array/5.10-port/artifacts/KERNEL-HYBRID419-20261111/g2/Image',
          '419-g7':'/array/5.10-port/artifacts/KERNEL-HYBRID419-20261111/g7/Image',
          '510-g2':'/array/5.10-port/artifacts/KERNEL-PERF30-20261112/gcc/g2/Image',
          '510-g7':'/array/5.10-port/artifacts/KERNEL-PERF30-20261112/gcc/g7/Image'}
        if not all(Path(p).exists() for p in source.values()):self.skipTest('kernel artifact inputs unavailable')
        reference=Path('/andr36oid/work/reports/hybrid-release-20261111/ASTRA-KGZ-EVIDENCE/kgz-pack.py')
        spec=importlib.util.spec_from_file_location('astra_kgz',reference);astra=importlib.util.module_from_spec(spec);spec.loader.exec_module(astra)
        output=os.environ.get('OTA_KERNEL_ARTIFACTS');rows=[]
        for name,file in source.items():
            raw=Path(file).read_bytes();gz,meta=pack.make(raw)
            self.assertEqual((gz,meta),astra.make(raw));self.assertEqual(pack.verify(gz,meta),raw)
            row=dict(name=name,source=file,raw_bytes=len(raw),gzip_bytes=len(gz),saved_bytes=len(raw)-len(gz)-52,raw_sha256=hashlib.sha256(raw).hexdigest(),gzip_sha256=hashlib.sha256(gz).hexdigest(),metadata_sha256=hashlib.sha256(meta).hexdigest(),header=pack.header(raw));rows.append(row)
            if output:
                p=Path(output)/name;p.mkdir(parents=True,exist_ok=True);(p/'Image.raw').write_bytes(raw);(p/'Image.gz').write_bytes(gz);(p/'Image.gz.meta').write_bytes(meta)
        if output:(Path(output)/'PAIRS.json').write_text(json.dumps(rows,indent=2)+'\n')
if __name__=='__main__':unittest.main()
