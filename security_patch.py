from pathlib import Path
import re, shutil, subprocess, sys, time

p = Path("index.html")
s = p.read_text()
original = s

if "function validateScorecardData(data)" in s:
    sys.exit("Patch already installed. No changes made.")

validator = r'''
      function validateScorecardData(data) {
        if (!Array.isArray(data) || data.length !== DEFAULT_DATA.length)
          throw new Error('Invalid categories');

        const categories = new Set();
        const milestoneIds = new Set();
        const result = [];

        for (const cat of data) {
          if (!cat || typeof cat !== 'object' ||
              typeof cat.id !== 'string' ||
              typeof cat.title !== 'string' ||
              typeof cat.subtitle !== 'string' ||
              !Array.isArray(cat.milestones))
            throw new Error('Malformed category');

          const base = DEFAULT_DATA.find(x => x.id === cat.id);
          if (!base || categories.has(cat.id) ||
              cat.title.length > 120 || cat.subtitle.length > 200 ||
              cat.milestones.length > 100)
            throw new Error('Invalid category');

          categories.add(cat.id);
          const baseline = new Set(base.milestones.map(x => x.id));
          const received = new Set();

          const milestones = cat.milestones.map(m => {
            if (!m || typeof m !== 'object' ||
                typeof m.id !== 'string' ||
                !/^[a-zA-Z0-9_-]{1,64}$/.test(m.id) ||
                milestoneIds.has(m.id) ||
                typeof m.title !== 'string' || !m.title.trim() ||
                m.title.length > 120 ||
                typeof m.description !== 'string' ||
                m.description.length > 1000 ||
                typeof m.completed !== 'boolean' ||
                !(m.completedAt === null ||
                  (typeof m.completedAt === 'string' &&
                   m.completedAt.length <= 80)) ||
                typeof m.notes !== 'string' || m.notes.length > 5000 ||
                typeof m.isCustom !== 'boolean')
              throw new Error('Invalid milestone');

            const isBase = baseline.has(m.id);
            if (isBase && m.isCustom !== false)
              throw new Error('Invalid built-in milestone');

            if (!isBase &&
                (!m.isCustom || !/^custom-[0-9]{1,20}$/.test(m.id)))
              throw new Error('Invalid custom milestone');

            if (isBase) received.add(m.id);
            milestoneIds.add(m.id);
            return { ...m };
          });

          if (received.size !== baseline.size)
            throw new Error('Missing built-in milestone');

          result.push({
            ...cat, icon: base.icon, accent: base.accent, milestones
          });
        }

        if (categories.size !== DEFAULT_DATA.length)
          throw new Error('Missing category');

        return result;
      }

'''

def replace_once(pattern, replacement, source, label):
    updated, count = re.subn(pattern, replacement, source,
                             count=1, flags=re.S)
    if count != 1:
        raise RuntimeError("Could not safely patch " + label)
    return updated

try:
    s = replace_once(
        r'      function loadState\(\) \{.*?\n      \}\n\n      /\*\*.*?\*/\n      function saveState\(\)',
        '''      function loadState() {
        try {
          const raw = localStorage.getItem(STORAGE_KEY);
          if (!raw) return structuredClone(DEFAULT_DATA);
          return validateScorecardData(JSON.parse(raw));
        } catch (err) {
          console.error('Saved scorecard data failed validation:', err);
          return structuredClone(DEFAULT_DATA);
        }
      }

      function saveState()''',
        s, "loadState"
    )

    anchor = "      function loadState() {"
    if anchor not in s:
        raise RuntimeError("loadState insertion point missing")
    s = s.replace(anchor, validator + anchor, 1)

    s = replace_once(
        r'      function deleteCustomMilestone\(catId, mId\) \{.*?\n      \}',
        '''      function deleteCustomMilestone(catId, mId) {
        const category = scorecardData.find(c => c.id === catId);
        if (!category) return;

        const milestone = category.milestones.find(m => m.id === mId);
        if (!milestone || milestone.isCustom !== true) {
          showToast('Built-in milestones cannot be deleted.', 'error');
          return;
        }

        category.milestones = category.milestones.filter(m => m.id !== mId);
        openDrawers.delete(mId);
        saveState();
        renderScorecard();
        showToast('Custom milestone removed.');
      }''',
        s, "custom deletion"
    )

    s = replace_once(
        r"      document\.getElementById\('import-file-input'\)\.addEventListener\('change', \(e\) => \{.*?\n      \}\);",
        '''      document.getElementById('import-file-input').addEventListener('change', (e) => {
        const file = e.target.files[0];
        if (!file) return;

        if (file.size > 1024 * 1024) {
          showToast('Import file exceeds the 1 MB limit.', 'error');
          e.target.value = '';
          return;
        }

        const reader = new FileReader();
        reader.onload = (event) => {
          const previousData = scorecardData;
          try {
            const parsed = JSON.parse(event.target.result);
            const incoming = Array.isArray(parsed) ? parsed : parsed.categories;
            scorecardData = validateScorecardData(incoming);
            saveState();
            renderScorecard();
            showToast('Scorecard backup restored successfully.');
          } catch (err) {
            scorecardData = previousData;
            console.error('Scorecard import rejected:', err);
            showToast('Invalid or unsafe backup. Import aborted.', 'error');
          } finally {
            e.target.value = '';
          }
        };
        reader.onerror = () => {
          showToast('Unable to read import file.', 'error');
          e.target.value = '';
        };
        reader.readAsText(file);
      });''',
        s, "import handler"
    )

    backup = Path("backups") / (
        "index.pre-patch-" + time.strftime("%Y%m%d_%H%M%S") + ".html"
    )
    shutil.copy2(p, backup)
    p.write_text(s)

    scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', s, re.S)
    Path(".scorecard-check.js").write_text(
        "\n".join(x for x in scripts if x.strip())
    )

    check = subprocess.run(
        ["node", "--check", ".scorecard-check.js"],
        capture_output=True, text=True
    )
    if check.returncode:
        raise RuntimeError("JavaScript syntax check failed:\n" + check.stderr)

    print("SECURITY PATCH APPLIED")
    print("JavaScript syntax: PASS")
    print("Rollback backup:", backup)
    print("File size:", p.stat().st_size, "bytes")

except Exception as error:
    if 'backup' in locals() and backup.exists():
        shutil.copy2(backup, p)
        print("PATCH FAILED — source restored from backup")
    else:
        print("PATCH FAILED — original source was not changed")
    print(error)
    sys.exit(1)

finally:
    Path(".scorecard-check.js").unlink(missing_ok=True)
