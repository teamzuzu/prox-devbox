import tempfile
import unittest
from argparse import Namespace
from base64 import b64encode
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import devbox
from devbox_config import load_settings


class DevboxCLI(unittest.TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    config = Path(directory.name) / 'devbox.ini'
    sample = (Path(__file__).resolve().parents[1] / 'devbox.ini.default').read_text()
    algorithm = b'ssh-ed25519'
    blob = len(algorithm).to_bytes(4, 'big') + algorithm + (32).to_bytes(4, 'big') + bytes(32)
    sample = sample.replace('ssh-rsa cioieocieo', 'ssh-ed25519 ' + b64encode(blob).decode())
    sample = sample.replace('cloudinitpass = admin', 'cloudinitpass = example%value')
    config.write_text(sample, encoding='utf-8')
    self.cfg = load_settings(config)
    for patcher in (patch.object(devbox, 'CONFIG_PATH', config),
                    patch.object(devbox, 'load_settings', return_value=self.cfg),
                    patch('devbox_config.pvesh_get', side_effect=self.pvesh_get),
                    patch('devbox_proxmox.pve_run', side_effect=self.qm),
                    patch('verb_nodes.pve_run', side_effect=self.qm),
                    patch('verb_image.pve_run', side_effect=self.image_command)):
      patcher.start()
      self.addCleanup(patcher.stop)

    self.base = self.cfg.dev_id
    self.vmid = self.base + 1
    self.vms = {}
    self.calls = []
    self.fail = None
    self.replacement_on_failure = False
    self.ssh_rc = 255

  def owned_template(self):
    self.vms[self.base] = {
      'name': 'devboximg', 'template': 1, 'tags': self.cfg.ownership_tag(template=True),
      'scsi0': 'local-lvm:disk,discard=on', 'digest': '1234',
    }

  def add_node(self, *, managed=True):
    self.vms[self.vmid] = {'name': 'example', 'digest': '5678'}
    if managed:
      self.vms[self.vmid]['tags'] = self.cfg.ownership_tag()

  def pvesh_get(self, path, **params):
    if path == '/cluster/resources':
      return [dict(type='qemu', node=self.cfg.node, vmid=id_, name=vm['name'])
              for id_, vm in self.vms.items()]
    if path.endswith('/config'):
      vmid = int(path.split('/')[-2])
      if vmid not in self.vms:
        raise RuntimeError('VM config is absent')
      return dict(self.vms[vmid])
    if path.endswith('/content'):
      return [{'volid': 'local-lvm:disk', 'size': 1024**3}]
    if path.endswith('/storage'):
      return [{'storage': 'local-lvm', 'content': 'images'}]
    if path.endswith('/network'):
      return [{'iface': 'vmbr0'}]
    raise AssertionError(path)

  def qm(self, args, **kwargs):
    _, command, vmid, *rest = args
    self.calls.append((command, vmid, rest))
    if command == self.fail:
      if self.replacement_on_failure:
        self.vms[vmid]['description'] = 'unrelated VM'
      raise RuntimeError(f'mock {command} failure')
    if command == 'clone':
      self.vms[rest[0]] = {'name': rest[rest.index('--name') + 1],
                            'description': rest[rest.index('--description') + 1] + '\n'}
    if command == 'set' and '--tags' in rest:
      self.vms[vmid]['tags'] = rest[rest.index('--tags') + 1]
    if command == 'status':
      return 'status: stopped'
    if command == 'destroy':
      del self.vms[vmid]
    return ''

  def image_command(self, args, **kwargs):
    if args[0] == 'virt-customize':
      self.calls.append(('virt-customize', None, []))
      if self.fail == 'virt-customize':
        raise RuntimeError('mock customisation failure')
      return ''
    result = self.qm(args, **kwargs)
    _, command, vmid, *rest = args
    if command == 'create':
      self.vms[vmid] = dict(
        name=rest[rest.index('--name') + 1], tags=rest[rest.index('--tags') + 1],
        description=rest[rest.index('--description') + 1], digest='new',
      )
    if command == 'template':
      self.vms[vmid]['template'] = 1
    return result

  def cli(self, *args):
    output = StringIO()
    with redirect_stdout(output), redirect_stderr(output):
      try:
        code = devbox.main(list(args))
      except SystemExit as exc:  # argparse syntax errors
        code = exc.code
    return code, output.getvalue()

  def test_config_treats_percent_as_literal(self):
    self.assertEqual(self.cfg.cloudinitpass, 'example%value')

  def test_unmanaged_guest_cannot_be_destroyed(self):
    self.add_node(managed=False)
    self.assertEqual(self.cli('nodes', 'destroy', 'example')[0], 1)
    self.assertEqual(self.calls, [])

  def test_confirmation_is_bound_to_vmid(self):
    self.add_node()
    rc, message = self.cli('nodes', 'destroy', 'example', '--vmid', str(self.vmid + 1))
    self.assertEqual(rc, 1)
    self.assertIn('VMID changed', message)
    self.assertEqual(self.calls, [])

  def test_managed_guest_can_be_destroyed(self):
    self.add_node()
    self.assertEqual(self.cli('nodes', 'destroy', 'example', '--vmid', str(self.vmid))[0], 0)
    self.assertNotIn(self.vmid, self.vms)

  def test_explicit_adoption_preserves_tags(self):
    self.add_node(managed=False)
    self.vms[self.vmid]['tags'] = 'keep-me'
    self.assertEqual(self.cli('nodes', 'adopt', str(self.vmid))[0], 0)
    self.assertEqual(self.vms[self.vmid]['tags'], f'keep-me;{self.cfg.ownership_tag()}')
    self.assertIn('--digest', self.calls[0][2])

  def test_resize_failure_removes_the_new_clone(self):
    self.owned_template()
    self.fail = 'resize'
    code, message = self.cli('nodes', 'create', 'example')
    self.assertEqual(code, 1)
    self.assertIn('new VM was removed', message)
    self.assertNotIn(self.vmid, self.vms)
    self.assertIn(self.base, self.vms)

  def test_resize_failure_does_not_remove_a_different_guest(self):
    self.owned_template()
    self.fail = 'resize'
    self.replacement_on_failure = True
    code, message = self.cli('nodes', 'create', 'example')
    self.assertEqual(code, 1)
    self.assertIn('automatic cleanup did not complete', message)
    self.assertIn(self.vmid, self.vms)
    self.assertNotIn('destroy', [call[0] for call in self.calls])

  def test_network_failure_keeps_a_started_clone(self):
    self.owned_template()
    with patch('devbox_proxmox.internet_check', side_effect=RuntimeError('offline')):
      code, message = self.cli('nodes', 'create', 'example')
    self.assertEqual(code, 1)
    self.assertIn('was created and kept', message)
    self.assertIn(self.vmid, self.vms)
    self.assertIn('start', [call[0] for call in self.calls])

  def test_ssh_propagates_exit_status(self):
    self.add_node()
    with patch('verb_nodes.subprocess.run', return_value=Namespace(returncode=self.ssh_rc)):
      self.assertEqual(self.cli('nodes', 'ssh', 'example')[0], 255)

  def test_image_create_never_replaces_a_regular_vm(self):
    self.vms[self.base] = {'name': 'important'}
    with patch('verb_image.download_image') as download:
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 1)
    self.assertIn('regular VM', message)
    self.assertEqual(self.calls, [])
    download.assert_not_called()

  def test_image_create_never_replaces_an_unrelated_template(self):
    self.owned_template()
    self.vms[self.base].update(name='other-template', tags='')
    with patch('verb_image.download_image') as download:
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 1)
    self.assertIn('not a recognised devbox template', message)
    self.assertEqual(self.calls, [])
    download.assert_not_called()

  def test_image_create_refreshes_untagged_original_at_same_id(self):
    self.owned_template()
    self.vms[self.base].update(tags='', description='devbox 2026-12-01 14:33:22.713539\n')
    with patch('verb_image.download_image') as download:
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 0, message)
    download.assert_called_once()
    self.assertEqual([call[0] for call in self.calls],
                     ['virt-customize', 'destroy', 'create', 'set', 'template'])
    self.assertTrue(all(call[1] == self.base for call in self.calls[1:]))
    self.assertEqual(self.vms[self.base]['template'], 1)
    self.assertEqual(self.vms[self.base]['tags'], self.cfg.ownership_tag(template=True))

  def test_image_create_on_free_id_does_not_destroy_anything(self):
    with patch('verb_image.download_image'):
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 0, message)
    self.assertEqual([call[0] for call in self.calls], ['virt-customize', 'create', 'set', 'template'])

  def test_image_refresh_stops_if_proxmox_refuses_destroy(self):
    self.owned_template()
    with patch('verb_image.download_image'), patch('verb_image.pve_run', wraps=self.image_command) as pve:
      def reject_destroy(args, **kwargs):
        if args[:2] == ['qm', 'destroy']:
          raise RuntimeError('base volume is still in use by linked clone')
        return self.image_command(args, **kwargs)
      pve.side_effect = reject_destroy
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 1)
    self.assertIn('linked clone', message)
    self.assertEqual([call[0] for call in self.calls], ['virt-customize'])
    self.assertEqual(self.vms[self.base]['digest'], '1234')

  def test_image_refresh_does_not_touch_template_when_customisation_fails(self):
    self.owned_template()
    self.fail = 'virt-customize'
    with patch('verb_image.download_image'):
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 1)
    self.assertIn('mock customisation failure', message)
    self.assertEqual([call[0] for call in self.calls], ['virt-customize'])
    self.assertEqual(self.vms[self.base]['digest'], '1234')

  def test_image_refresh_rechecks_template_after_preparation(self):
    self.owned_template()
    def change_template(*_):
      self.vms[self.base]['digest'] = 'changed'
    with patch('verb_image.download_image', side_effect=change_template):
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 1)
    self.assertIn('changed during image preparation', message)
    self.assertEqual([call[0] for call in self.calls], ['virt-customize'])
    self.assertEqual(self.vms[self.base]['digest'], 'changed')

  def test_image_refresh_reports_if_replacement_fails_after_removal(self):
    self.owned_template()
    self.fail = 'create'
    with patch('verb_image.download_image'):
      code, message = self.cli('image', 'create')
    self.assertEqual(code, 1)
    self.assertIn('was removed but its replacement could not be created', message)

  def test_unimplemented_image_update_is_rejected(self):
    code, message = self.cli('image', 'update')
    self.assertEqual(code, 1)
    self.assertIn('image update is not implemented; no changes made.', message)
    self.assertEqual(self.calls, [])

  def test_original_human_readable_menus_and_hint(self):
    self.assertEqual(self.cli(), (0, 'devbox:usage: [verb] [command]\nverbs:\n- config\n- image\n- nodes\n'))
    self.assertEqual(self.cli('image'), (0, 'devbox:image: [command]\ncommands:\n'
                     '- info\n- create\n- update\n- destroy\n'))
    self.assertEqual(self.cli('nodes'), (0, 'devbox:nodes: [command]\ncommands:\n'
                     '- info\n- create [hostname]\n- destroy [hostname]\n'
                     '- terminal [hostname]\n- ssh [hostname]\n- reboot [hostname]\n'))
    self.assertEqual(self.cli('nodes', 'ssh'), (0, 'devbox:nodes: ssh [hostname]\n'))
    self.assertEqual(self.cli('nodes', 'ssh', '--help'), self.cli('nodes', 'ssh'))
    self.assertEqual(self.cli('nodes', '--help'), self.cli('nodes'))
    self.assertEqual(self.calls, [])

  def test_info_lists_untagged_legacy_nodes_without_modifying_them(self):
    self.owned_template()
    self.add_node(managed=False)
    code, message = self.cli('nodes', 'info')
    self.assertEqual(code, 0)
    self.assertEqual(message, (f'{self.vmid}:[{self.cfg.node}]-example: '
                               f'{self.cfg.vmip(self.vmid)}/{self.cfg.network_mask}\n'))
    self.assertNotIn('tags', self.vms[self.vmid])
    self.assertEqual(self.calls, [])

  def test_destroy_flag_without_hostname_does_not_modify_any_vm(self):
    self.add_node()
    self.assertEqual(self.cli('nodes', 'destroy', '--vmid', str(self.vmid))[0], 1)
    self.assertIn(self.vmid, self.vms)
    self.assertEqual(self.calls, [])


if __name__ == '__main__':
  unittest.main()
