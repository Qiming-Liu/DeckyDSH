import { Focusable, ModalRoot, showModal, Toggle } from "@decky/ui";
import { useEffect, useState } from "react";
import { SKILL_TEXT } from "../data/skills";
import { SkillInfo, skillsDelete, skillsList, skillsSetEnabled } from "../utils/backend";
import { getLanguage, useT } from "../utils/i18n";
import { colors, mono } from "../utils/theme";
import { TrashIcon } from "./icons";
import { Button, Row, RowGroup, SectionTitle } from "./shell";

type T = ReturnType<typeof useT>;

/** Settings > Skills: turn the agent's skills on or off, and delete ones added on the device. */
export default function SkillsPage({ t }: { t: T }) {
  const [skills, setSkills] = useState<SkillInfo[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => { void skillsList().then(setSkills).catch(() => setFailed(true)); }, []);

  const run = async (change: Promise<SkillInfo[]>) => {
    try {
      setSkills(await change);
      setFailed(false);
    } catch {
      setFailed(true);
      void skillsList().then(setSkills).catch(() => undefined);
    }
  };
  const toggle = (skill: SkillInfo, enabled: boolean) => {
    setSkills(list => list?.map(s => s.id === skill.id && s.source === skill.source ? { ...s, enabled } : s) ?? list);
    void run(skillsSetEnabled(skill.id, skill.source, enabled));
  };
  const remove = (skill: SkillInfo) => showModal(<DeleteSkillModal t={t} name={skill.name} onConfirm={() => void run(skillsDelete(skill.id))} />);

  const row = (skill: SkillInfo) => {
    const text = SKILL_TEXT[skill.id]?.[getLanguage()];
    return <Row key={`${skill.source}:${skill.id}`} title={text?.[0] ?? skill.name}
      description={<>{text?.[1] ?? skill.description.split(" - ")[0]} <span style={{ ...mono, opacity: .7 }}>{skill.name}</span></>}>
      {skill.source === "user" && <Button onClick={() => remove(skill)} style={{ minWidth: 0, padding: "0 12px" }}>
        <TrashIcon size={16} />{t("skillDelete")}
      </Button>}
      <Toggle value={skill.enabled} onChange={value => toggle(skill, value)} />
    </Row>;
  };

  const shipped = skills?.filter(s => s.source === "bundled") ?? [];
  const mine = skills?.filter(s => s.source === "user") ?? [];
  return <div style={{ padding: "0 8px 16px 0" }}>
    <div style={{ fontSize: 13, lineHeight: 1.45, color: colors.muted, padding: "2px 4px 8px" }}>{t("skillsIntro")}</div>
    {failed && <div style={{ fontSize: 13, color: colors.danger, padding: "0 4px 8px" }}>{t("skillsFailed")}</div>}
    <SectionTitle first>{t("skillsShipped")}</SectionTitle>
    <RowGroup>{shipped.map(row)}</RowGroup>
    {mine.length > 0 && <>
      <SectionTitle>{t("skillsMine")}</SectionTitle>
      <RowGroup>{mine.map(row)}</RowGroup>
    </>}
  </div>;
}

function DeleteSkillModal({ t, name, onConfirm, closeModal }: { t: T; name: string; onConfirm: () => void; closeModal?: () => void }) {
  return <ModalRoot closeModal={closeModal} className="dsh-dialog">
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ fontSize: 22, fontWeight: 700, color: colors.text }}>{t("skillDeleteTitle", { name })}</div>
      <div style={{ fontSize: 14, color: colors.muted }}>{t("skillDeleteBody")}</div>
      <Focusable flow-children="row" style={{ display: "flex", gap: 8, justifyContent: "flex-end", paddingTop: 4 }}>
        <Button onClick={closeModal}>{t("cancel")}</Button>
        <Button style={{ background: colors.danger }} onClick={() => { onConfirm(); closeModal?.(); }}>{t("skillDelete")}</Button>
      </Focusable>
    </div>
  </ModalRoot>;
}
