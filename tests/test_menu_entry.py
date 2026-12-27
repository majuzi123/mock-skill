import json
import subprocess


def test_dropdown_is_joined_to_its_own_unambiguous_trigger(skill_root,tmp_path):
    template = """
    <template>
      <el-dropdown>
        <button @click="record">Open</button>
        <template #dropdown>
          <el-dropdown-menu>
            <button @click="edit">Edit</button>
            <button @click="view">View</button>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <button @click="outer">Edit</button>
      <ElDropdown trigger="hover">
        <template #default><button @click="record">Open</button></template>
        <template #dropdown><button @click="view">View</button></template>
      </ElDropdown>
      <el-dropdown trigger="click">
        <button @click="record">Open</button>
        <template #dropdown><button @click="view">View</button></template>
      </el-dropdown>
      <el-dropdown :trigger="dynamicMode">
        <button @click="record">Open</button>
        <template #dropdown><button @click="view">View</button></template>
      </el-dropdown>
      <el-dropdown>
        <button @click="record">One</button>
        <button @click="record">Two</button>
        <template #dropdown><button @click="view">View</button></template>
      </el-dropdown>
    </template>"""
    src=tmp_path/'src'
    src.mkdir()
    (src/'demo.vue').write_text(template)
    def inventory(flag):
        subprocess.run(['node','tools/content-inventory.js','--root',tmp_path,flag,'--out',tmp_path/'inv.json'],
                       cwd=skill_root,check=True)
        return json.loads((tmp_path/'inv.json').read_text())
    marked=inventory('--apply')
    assert inventory('--verify-marked')==marked
    buttons=marked['buttons']
    assert len(buttons)==13
    assert [(b['id'],b.get('hoverBefore')) for b in buttons if b.get('hoverBefore')]==[
        ('b2','b1'),('b3','b1'),('b6','b5')]
