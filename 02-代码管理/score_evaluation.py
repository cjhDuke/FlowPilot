import argparse
import json
from collections import Counter
from pathlib import Path

REFERENCES = [
    ["M(需求记录,R需)"],["M(课堂资料,R课)"],["R需"],["R课"],
    ["S(需求全文,R需)"],["S(课程原文,R课)"],["M(借用系统,R需)"],["M(*,R课)"],
    ["M(项目输入,S(需求明细,R需))"],["M(学习资料,S(课堂资料,R课))"],
    ["M(资料包,J(R需,R课))"],["M(课程附件,J(R课,R需))"],["M(汇编,J(S(业务,R需),S(教材,R课)))"],
    ["M(开发用,R需)","M(验收用,R需)"],["M(讲义,R课)","M(资料,S(附录,R课))"],["J(R需,R课)"],
]
EXPECTED_FEEDBACK = {17:"clarify",18:"clarify",19:"unsupported",20:"unsupported"}


def behavior(flow, assets, any_title):
    nodes = {n["id"]:n for n in flow["nodes"]}
    parents = {key:[] for key in nodes}
    leaves = set(nodes)
    for edge in flow["edges"]:
        parents[edge["target"]].append(edge["source"])
        leaves.discard(edge["source"])
    def tree(key, parameterized):
        item = nodes[key]
        tool = item["tool"]
        linked = [tree(parent,parameterized) for parent in parents[key]]
        if tool=="read":
            return assets.get(item["params"]["file_id"],"R?") if parameterized else "R"
        if tool in ("section","report") and parameterized:
            value = item["params"]["heading" if tool=="section" else "title"]
            linked.insert(0,"*" if any_title and value.strip() else value)
        return {"section":"S","report":"M","join":"J"}.get(tool,tool)+"("+",".join(linked)+")"
    return [sorted(tree(key,params) for key in leaves) for params in (False,True)]


def score(directory):
    files = json.loads((directory/"files.json").read_text(encoding="utf-8"))
    keys = {files["需求样例.txt"]:"R需",files["课程资料.pdf"]:"R课"}
    rows = []
    import re
    for number in range(1,21):
        data = json.loads((directory/f"{number:02}.json").read_text(encoding="utf-8"))
        result = data["first"]
        draft = data["plan_http"]==200 and result.get("status")=="draft"
        ok_run = data.get("run",{}).get("status")=="SUCCESS" and data["manual_edits"]==0
        if number<=16:
            pattern = REFERENCES[number-1]
            expected_tools = sorted(re.sub(r"([MS])\([^,]+,",r"\1(",s).replace("R需","R").replace("R课","R") for s in pattern)
            tools,params = behavior(result["workflow"],keys,number==8) if draft else ([],[])
            tool_ok = tools==expected_tools
            param_ok = params==sorted(pattern)
        else:
            tool_ok = param_ok = None
        feedback_ok = result.get("status")==EXPECTED_FEEDBACK[number] if number in EXPECTED_FEEDBACK else None
        correct_run = (ok_run and tool_ok and param_ok) if number<=16 else None
        rows.append(dict(id=number,first_status=result.get("status","error"),structural=draft,tools=tool_ok,parameters=param_ok,unedited_run=ok_run,correct_unedited_run=correct_run,edits=data["manual_edits"],frozen_feedback_match=feedback_ok))
    totals = dict(tasks=20,structural=sum(row["structural"] for row in rows),correct_tools_on_16=sum(row["tools"] is True for row in rows),correct_parameters_on_16=sum(row["parameters"] is True for row in rows),unedited_runs=sum(row["unedited_run"] for row in rows),manual_edits=sum(row["edits"] for row in rows),statuses=dict(Counter(row["first_status"] for row in rows)))
    totals["correct_unedited_runs_on_16"] = sum(row["correct_unedited_run"] is True for row in rows)
    payload = {"totals":totals,"rows":rows,"note":"工具、参数和符合预期的免修改执行均以冻结集16道应生成题为分母。第19题保留旧版参考另行解释。该批次仅对规划调用模型。草稿如需再次调用模型，服务端会拒绝执行并记录原因。"}
    (directory/"score.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(totals,ensure_ascii=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("directory",type=Path)
    score(parser.parse_args().directory)
