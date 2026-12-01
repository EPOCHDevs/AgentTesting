import copy
import json
from pathlib import Path
import tempfile
import os
import unittest
from tools.native_share_handoff import canonical, plan, sha

class TestHandoff(unittest.TestCase):
    def setup_manifest(self, root: Path, populated=False):
        captures=root/'captured';captures.mkdir();records=[]
        def capture(source, raw):
            p=captures/(sha(raw)+'.bin');p.write_bytes(raw)
            row={'source':source,'snapshot':str(p),'sha256':sha(raw),'bytes':len(raw),'status':'captured_stable_whole_file'};records.append(row);return row
        request='{}';intent={'ownerId':'owner','sourceDefinitionId':'definition','sourceExecutionId':'execution','operationId':'op','requestJson':request,'requestDigest':sha(request.encode()),'shareId':'share'}
        state={'version':1,'sources':[{'owner':'owner','definition':'definition','closed':False,'epoch':0}],'operations':[{'intent':intent,'phase':1,'snapshot':None}],'grants':[]}
        if populated:
            data=b'captured-only-arrow';display={'object_id':'obj','sha256':sha(data),'bytes':len(data)}
            key='shares/owner/share/snapshots/1-candidate/snapshot.json'
            snapshot={'publication':{'share_id':'share','publication_id':'publication','snapshot_version':1,'native_study':{'definition_id':'definition','execution_id':'execution'},'objects':[display]},'objects':[{'key':key.removesuffix('snapshot.json')+'objects/obj.arrow','display':display}]}
            raw=canonical(snapshot);capture('/runtime/personal_content/'+key,raw);capture('/runtime/personal_content/'+snapshot['objects'][0]['key'],data)
            pointer={'snapshotVersion':1,'snapshotKey':key,'contentDigest':sha(raw)};state['operations'][0]['snapshot']=pointer
            state['grants']=[{'share_id':'share','owner_id':'owner','resource_type':'study_publication','resource_id':'publication','source_definition_id':'definition','source_execution_id':'execution','publication_state':'ready','snapshot_version':1,'snapshot_key':key,'content_digest':sha(raw),'schema_version':1,'frozen_at_ms':1,'created_at_ms':1,'expires_at_ms':0,'view_count':7,'last_viewed_at_ms':2,'audience':'named_subjects','subjects':['b','a'],'extra_preserved':{'x':'exact'}}]
        state_rec=capture('/runtime/shares/study-publications/state.json',canonical(state))
        manifest={'state':state_rec,'all_captured':records,'actual_project_root':'/runtime'};file=root/'manifest.json';file.write_bytes(canonical(manifest));return file,state,manifest
    def test_empty_scope_is_deterministic_and_keeps_historical_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,state,_=self.setup_manifest(Path(tmp));digest=sha(file.read_bytes());first=plan(file,digest)
            self.assertEqual(first,plan(file,digest));self.assertEqual(first['status'],'no_current_grants');self.assertEqual(first['retained_operation_receipts'][0]['raw_operation'],state['operations'][0]);self.assertFalse(first['migration_authorized_by_this_output'])
    def test_orphan_capturing_receipt_is_not_a_clean_empty_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,state,manifest=self.setup_manifest(Path(tmp));state['operations'][0]['phase']=0;raw=canonical(state);p=Path(tmp)/'captured'/(sha(raw)+'.bin');p.write_bytes(raw);manifest['state']={**manifest['state'],'snapshot':str(p),'sha256':sha(raw),'bytes':len(raw)};manifest['all_captured']=[manifest['state']];file.write_bytes(canonical(manifest));result=plan(file,sha(file.read_bytes()));self.assertEqual(result['status'],'blocked_pending_fence_or_evidence');self.assertIn('unresolved_operation_without_transfer',result['global_blockers'])
    def test_wrong_manifest_hash_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,_,_=self.setup_manifest(Path(tmp))
            with self.assertRaises(ValueError):plan(file,'0'*64)
    def test_symlinked_capture_root_and_intermediate_components_refuse(self):
        for mode in ['root', 'intermediate', 'file']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);file,_,manifest=self.setup_manifest(root)
                capture=Path(manifest['state']['snapshot'])
                if mode=='root':
                    outside=root/'outside';(root/'captured').rename(outside);os.symlink(outside,root/'captured',target_is_directory=True)
                elif mode=='intermediate':
                    outside=root/'outside';outside.mkdir();new=outside/capture.name;capture.rename(new);os.symlink(outside,root/'captured'/'nested',target_is_directory=True);manifest['state']['snapshot']=str(root/'captured'/'nested'/capture.name);file.write_bytes(canonical(manifest))
                else:
                    outside=root/'outside';capture.rename(outside);os.symlink(outside,capture)
                with self.assertRaises(ValueError):plan(file,sha(file.read_bytes()))
    def test_modified_capture_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,_,manifest=self.setup_manifest(Path(tmp));Path(manifest['state']['snapshot']).write_bytes(b'changed')
            with self.assertRaises(ValueError):plan(file,sha(file.read_bytes()))
    def test_no_arbitrary_source_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,_,manifest=self.setup_manifest(Path(tmp));outside=Path(tmp)/'outside';outside.write_bytes(b'{}');manifest['state']['snapshot']=str(outside);file.write_bytes(canonical(manifest))
            with self.assertRaises(ValueError):plan(file,sha(file.read_bytes()))
    def test_populated_capture_preserves_acl_and_remains_unadmitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,state,_=self.setup_manifest(Path(tmp),True);original=copy.deepcopy(state);result=plan(file,sha(file.read_bytes()));item=result['transfers'][0]
            self.assertEqual(item['raw_grant'],original['grants'][0]);self.assertEqual(item['raw_grant']['subjects'],['b','a']);self.assertEqual(len(item['accepted_versions']),1);self.assertFalse(item['write_admitted']);self.assertIn('native_writer_fence_not_established',item['blockers']);self.assertIn('native_snapshot_decoder_required',item['blockers']);self.assertEqual(state,original)
    def test_capturing_and_missing_bytes_are_not_reconstructed(self):
        with tempfile.TemporaryDirectory() as tmp:
            file,_,manifest=self.setup_manifest(Path(tmp),True);raw=Path(manifest['state']['snapshot']).read_bytes();state=json.loads(raw);state['operations'].append({**copy.deepcopy(state['operations'][0]),'phase':0});state_raw=canonical(state);p=Path(tmp)/'captured'/(sha(state_raw)+'.bin');p.write_bytes(state_raw);manifest['state']={**manifest['state'],'snapshot':str(p),'sha256':sha(state_raw),'bytes':len(state_raw)};manifest['all_captured']=[manifest['state']];file.write_bytes(canonical(manifest));issues=plan(file,sha(file.read_bytes()))['transfers'][0]['blockers'];self.assertIn('capturing_or_unknown_operation',issues);self.assertIn('missing_accepted_snapshot_bytes',issues)
if __name__=='__main__':unittest.main()
