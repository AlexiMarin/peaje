# AWS Resource Groups by Component tag: in the console (Resource Groups & Tag Editor) "peaje-dev-pey" lists
# every resource of the pey integration, separate from the core and shared ones.

resource "aws_resourcegroups_group" "component" {
  for_each = toset(["pey", "core", "shared", "web"])
  name     = "${local.name}-${each.key}"

  resource_query {
    query = jsonencode({
      ResourceTypeFilters = ["AWS::AllSupported"]
      TagFilters = [
        { Key = "Project", Values = [var.project] },
        { Key = "Stage", Values = [var.stage] },
        { Key = "Component", Values = [each.key] },
      ]
    })
  }
}
