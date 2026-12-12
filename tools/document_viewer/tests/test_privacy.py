import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

spec = importlib.util.spec_from_file_location('privacy_check', Path(__file__).resolve().parents[3]/'privacy_check.py')
privacy = importlib.util.module_from_spec(spec); spec.loader.exec_module(privacy)


class PrivacyTests(unittest.TestCase):
    def test_paths_email_and_secrets_are_detected_without_printing_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secret = 'gh'+'p_'+'a'*24
            text = '/'+ 'Users' + '/example/file\n'+'person'+'@'+'example.org\n'+secret
            (root/'source.txt').write_text(text)
            report = privacy.audit(root)
            self.assertEqual({row['category'] for row in report['findings']}, {'literal home path','email address','credential format'})
            self.assertNotIn(secret, str(report))

    def test_nested_archive_and_local_config_are_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); archive = root/'bundle.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('documents.json', '{}')
                bundle.writestr('module.py', 'Private'+'Identity')
            report = privacy.audit(archive, ['Private'+'Identity'])
            self.assertEqual({row['category'] for row in report['findings']}, {'local or runtime file','forbidden identifier'})

    def test_clean_source_is_accepted_and_generated_git_state_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root/'module.py').write_text('from pathlib import Path\nroot=Path.home()\n')
            (root/'.git').mkdir(); (root/'.git/config').write_text('machine-specific local state')
            report = privacy.audit(root)
            self.assertEqual(report['findings'], [])
            self.assertEqual(report['ignored_files'], 1)
            self.assertTrue(privacy.audit(root, strict=True)['findings'])

# Approved examples still receive PDF-specific content/privacy inspection.
from io import BytesIO
import hashlib
import json
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject


def example_pdf(*, text='Public example', metadata=None, hidden=None, action=False, attachment=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=300)
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({
        NameObject('/F1'): writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))})})
    contents = DecodedStreamObject()
    contents.set_data(('BT /F1 12 Tf 10 10 Td (' + text + ') Tj ET').encode())
    page[NameObject('/Contents')] = writer._add_object(contents.flate_encode())
    if metadata: writer.add_metadata(metadata)
    if hidden:
        stream = DecodedStreamObject(); stream.set_data(hidden)
        writer._add_object(stream.flate_encode())
    if action: writer.add_js("app.alert('example')")
    if attachment: writer.add_attachment('sample.txt', b'public attachment')
    output = BytesIO(); writer.write(output)
    return output.getvalue()


def allow_pdf(root, data, name='examples/demo.pdf', features=None):
    path = root/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
    manifest = {'version': 1, 'files': {name: hashlib.sha256(data).hexdigest()}}
    if features is not None: manifest['features'] = {name: features}
    (root/'public-assets.json').write_text(json.dumps(manifest))
    return path


class ApprovedPdfPrivacyTests(unittest.TestCase):
    def test_exact_approved_pdf_is_accepted_but_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = example_pdf()
            path = allow_pdf(root, data)
            self.assertEqual(privacy.audit(root, strict=True)['findings'], [])
            path.write_bytes(data + b'\nchanged')
            categories = {item['category'] for item in privacy.audit(root)['findings']}
            self.assertIn('public asset digest mismatch', categories)

    def test_unknown_pdf_has_no_blanket_exemption_even_when_content_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = example_pdf()
            allow_pdf(root, data)
            (root/'other.pdf').write_bytes(data)
            report = privacy.audit(root)
            self.assertTrue(any(item['file']=='other.pdf' and item['category']=='local or runtime file' for item in report['findings']))

    def test_metadata_extracted_text_and_orphan_compressed_stream_are_inspected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            address = 'person'+'@'+'example.org'
            data = example_pdf(metadata={'/Author': address})
            allow_pdf(root, data)
            report = privacy.audit(root)
            self.assertTrue(any(item['category']=='email address' for item in report['findings']))
            self.assertNotIn(address, str(report))
            # Separate text operators conceal the concatenated identifier from
            # both raw and decompressed stream scans; extraction must catch it.
            identifier = 'Private'+'Identity'
            data = example_pdf(text='Private) Tj (Identity')
            allow_pdf(root, data)
            report = privacy.audit(root, [identifier])
            self.assertTrue(any(item['category']=='forbidden identifier' for item in report['findings']))
            secret = 'gh'+'p_'+'a'*24
            data = example_pdf(hidden=secret.encode())
            self.assertNotIn(secret.encode(), data)
            allow_pdf(root, data)
            report = privacy.audit(root)
            self.assertTrue(any(item['category']=='credential format' for item in report['findings']))
            self.assertNotIn(secret, str(report))

    def test_active_pdf_and_attachments_remain_rejected_despite_exact_approval(self):
        for options, expected in (({'action': True}, 'PDF action or active content'),
                                  ({'attachment': True}, 'PDF embedded file')):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); allow_pdf(root, example_pdf(**options))
                report = privacy.audit(root)
                self.assertTrue(any(item['category']==expected for item in report['findings']), report)

    def test_internal_page_goto_is_accepted_but_remote_action_is_rejected(self):
        from pypdf.generic import ArrayObject
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            writer = PdfWriter()
            page = writer.add_blank_page(width=400, height=300)
            target = writer.add_blank_page(width=400, height=300)
            action = DictionaryObject({NameObject('/Type'): NameObject('/Action'),
                NameObject('/S'): NameObject('/GoTo'),
                NameObject('/D'): ArrayObject([target.indirect_reference, NameObject('/Fit')])})
            annotation = DictionaryObject({NameObject('/Type'): NameObject('/Annot'),
                NameObject('/Subtype'): NameObject('/Link'), NameObject('/A'): writer._add_object(action)})
            page[NameObject('/Annots')] = ArrayObject([writer._add_object(annotation)])
            output = BytesIO(); writer.write(output)
            allow_pdf(root, output.getvalue())
            self.assertEqual(privacy.audit(root)['findings'], [])
            action[NameObject('/S')] = NameObject('/GoToR')
            output = BytesIO(); writer.write(output)
            allow_pdf(root, output.getvalue())
            self.assertTrue(any(row['category']=='PDF action or active content' for row in privacy.audit(root)['findings']))

    def test_archive_prefix_and_wheel_package_manifest_are_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = example_pdf()
            for name, prefix in (('source.zip', 'presenter/'), ('package.whl', 'document_viewer/')):
                with self.subTest(name=name):
                    archive = root/name
                    with zipfile.ZipFile(archive, 'w') as bundle:
                        bundle.writestr(prefix+'public-assets.json', json.dumps({'version': 1, 'files': {
                            'examples/demo.pdf': hashlib.sha256(data).hexdigest()}}))
                        bundle.writestr(prefix+'examples/demo.pdf', data)
                    self.assertEqual(privacy.audit(archive)['findings'], [])

    def test_broken_pdf_and_unsafe_manifest_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); allow_pdf(root, b'%PDF-1.4\nbroken\n%%EOF')
            self.assertTrue(privacy.audit(root)['findings'])
            data = example_pdf(); allow_pdf(root, data)
            (root/'public-assets.json').write_text(json.dumps({'version': 1, 'files': {
                '../demo.pdf': hashlib.sha256(data).hexdigest()}}))
            categories = {item['category'] for item in privacy.audit(root)['findings']}
            self.assertIn('invalid public asset manifest', categories)
            self.assertIn('local or runtime file', categories)

    def test_decoded_pdf_stream_limit_is_not_bypassed_by_compression(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            allow_pdf(root, example_pdf(hidden=b'x'*4096))
            from unittest.mock import patch
            with patch.object(privacy, 'MAX_PDF_STREAM', 1024):
                categories = {item['category'] for item in privacy.audit(root)['findings']}
            self.assertIn('unreadable or oversized approved PDF', categories)

    def test_generated_files_keep_normal_and_strict_mode_behavior(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); allow_pdf(root, example_pdf())
            (root/'.git').mkdir(); (root/'.git/config').write_text('local state')
            (root/'__pycache__').mkdir(); (root/'__pycache__/module.pyc').write_bytes(b'local bytecode')
            report = privacy.audit(root)
            self.assertEqual(report['findings'], [])
            self.assertEqual(report['ignored_files'], 2)
            report = privacy.audit(root, strict=True)
            self.assertEqual(sum(row['category']=='generated or Git state in release payload' for row in report['findings']), 2)


class ActiveDemoAssetPrivacyTests(unittest.TestCase):
    def test_javascript_requires_per_file_feature_and_exact_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = example_pdf(action=True)
            path = allow_pdf(root, data)
            self.assertTrue(any(row['category']=='PDF action or active content' for row in privacy.audit(root)['findings']))
            allow_pdf(root, data, features=['pdf-javascript'])
            self.assertEqual(privacy.audit(root)['findings'], [])
            path.write_bytes(data+b'changed')
            self.assertTrue(any(row['category']=='public asset digest mismatch' for row in privacy.audit(root)['findings']))

    def test_feature_does_not_exempt_script_secrets_external_actions_or_api_calls(self):
        from pypdf.generic import TextStringObject
        from pypdf import PdfReader
        secret = 'gh'+'p_'+'a'*24
        for source in ("app.alert('"+secret+"')", "app.launchURL('https://example.org')"):
            with self.subTest(source=source[:10]), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); writer = PdfWriter(clone_from=BytesIO(example_pdf()))
                writer.add_js(source)
                output = BytesIO(); writer.write(output)
                allow_pdf(root, output.getvalue(), features=['pdf-javascript'])
                report = privacy.audit(root)
                expected = 'credential format' if secret in source else 'unsafe PDF JavaScript capability'
                self.assertTrue(any(row['category']==expected for row in report['findings']), report)
                self.assertNotIn(secret, str(report))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); writer = PdfWriter(clone_from=BytesIO(example_pdf(action=True)))
            writer._root_object[NameObject('/OpenAction')] = writer._add_object(DictionaryObject({
                NameObject('/S'): NameObject('/URI'), NameObject('/URI'): TextStringObject('https://example.org')}))
            output = BytesIO(); writer.write(output)
            allow_pdf(root, output.getvalue(), features=['pdf-javascript'])
            self.assertTrue(any(row['category']=='PDF action or active content' for row in privacy.audit(root)['findings']))

    def test_feature_scope_in_source_archive_and_wheel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = example_pdf(action=True)
            for name, prefix in (('source.zip', 'presenter/'), ('package.whl', 'document_viewer/')):
                with self.subTest(name=name):
                    archive = root/name
                    with zipfile.ZipFile(archive, 'w') as bundle:
                        bundle.writestr(prefix+'public-assets.json', json.dumps({'version': 1, 'files': {
                            'examples/demo.pdf': hashlib.sha256(data).hexdigest()}, 'features': {'examples/demo.pdf': ['pdf-javascript']}}))
                        bundle.writestr(prefix+'examples/demo.pdf', data)
                    self.assertEqual(privacy.audit(archive)['findings'], [])
                    # A second PDF with the same bytes does not inherit approval.
                    with zipfile.ZipFile(archive, 'a') as bundle: bundle.writestr(prefix+'examples/other.pdf', data)
                    self.assertTrue(any(row['category']=='local or runtime file' for row in privacy.audit(archive)['findings']))

    def test_unknown_feature_and_feature_for_unapproved_path_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = example_pdf(action=True)
            allow_pdf(root, data, features=['all-active-content'])
            self.assertTrue(any(row['category']=='invalid public asset manifest' for row in privacy.audit(root)['findings']))
            allow_pdf(root, data)
            manifest = json.loads((root/'public-assets.json').read_text())
            manifest['features'] = {'examples/unknown.pdf': ['pdf-javascript']}
            (root/'public-assets.json').write_text(json.dumps(manifest))
            self.assertTrue(any(row['category']=='invalid public asset manifest' for row in privacy.audit(root)['findings']))

    @staticmethod
    def gif(comment=None):
        from PIL import Image
        frames = [Image.new('RGB', (32, 24), color) for color in ('red', 'blue', 'green', 'yellow')]
        output = BytesIO()
        frames[0].save(output, format='GIF', save_all=True, append_images=frames[1:], duration=120, loop=0, comment=comment)
        for frame in frames: frame.close()
        return output.getvalue()

    def test_gif_exact_approval_all_frames_metadata_and_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = self.gif()
            path = allow_pdf(root, data, name='examples/animation.gif')
            self.assertEqual(privacy.audit(root)['findings'], [])
            path.write_bytes(data+b'changed')
            self.assertTrue(any(row['category']=='public asset digest mismatch' for row in privacy.audit(root)['findings']))
            address = 'person'+'@'+'example.org'
            allow_pdf(root, self.gif(address.encode()), name='examples/animation.gif')
            report = privacy.audit(root)
            self.assertTrue(any(row['category']=='email address' for row in report['findings']))
            self.assertNotIn(address, str(report))

    def test_gif_unapproved_files_limits_and_frame_buffer_inspection(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = self.gif()
            (root/'unapproved.gif').write_bytes(data)
            self.assertTrue(any(row['category']=='local or runtime file' for row in privacy.audit(root)['findings']))
            (root/'unapproved.gif').unlink()
            allow_pdf(root, data, name='examples/animation.gif')
            with patch.object(privacy, 'MAX_GIF_FRAMES', 3):
                self.assertTrue(any(row['category']=='unreadable or oversized approved GIF' for row in privacy.audit(root)['findings']))
            with patch.object(privacy, 'MAX_GIF_TOTAL_PIXELS', 32*24*3):
                self.assertTrue(any(row['category']=='unreadable or oversized approved GIF' for row in privacy.audit(root)['findings']))
            from PIL import Image
            original = Image.Image.tobytes
            frame_calls = []
            secret = ('gh'+'p_'+'a'*24).encode()
            def pixels(frame, *args, **kwargs):
                frame_calls.append(1)
                return secret if len(frame_calls)==4 else original(frame, *args, **kwargs)
            with patch.object(Image.Image, 'tobytes', pixels):
                report = privacy.audit(root)
            self.assertEqual(len(frame_calls), 4)
            self.assertTrue(any(row['category']=='credential format' for row in report['findings']))

    def test_gif_approval_is_scoped_in_archive_and_wheel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = self.gif()
            for name, prefix in (('source.zip', 'presenter/'), ('package.whl', 'document_viewer/')):
                with self.subTest(name=name):
                    archive = root/name
                    with zipfile.ZipFile(archive, 'w') as bundle:
                        bundle.writestr(prefix+'public-assets.json', json.dumps({'version': 1, 'files': {
                            'examples/animation.gif': hashlib.sha256(data).hexdigest()}}))
                        bundle.writestr(prefix+'examples/animation.gif', data)
                    self.assertEqual(privacy.audit(archive)['findings'], [])


if __name__ == '__main__':
    unittest.main()
