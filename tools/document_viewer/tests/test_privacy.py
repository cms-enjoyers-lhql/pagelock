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


def allow_pdf(root, data, name='examples/demo.pdf'):
    path = root/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
    manifest = {'version': 1, 'files': {name: hashlib.sha256(data).hexdigest()}}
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


if __name__ == '__main__':
    unittest.main()
