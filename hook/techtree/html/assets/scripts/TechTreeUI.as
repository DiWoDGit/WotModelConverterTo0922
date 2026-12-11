package
{
   import net.wg.gui.lobby.techtree.TechTreePage;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol57")]
   public dynamic class TechTreeUI extends TechTreePage
   {
      
      public function TechTreeUI()
      {
         super();
         this.__setProp_nationTree_TechTreeUI_nationTree_0();
         this.__setProp_nationsBar_TechTreeUI_nationsBar_0();
         this.__setProp_scrollBar_TechTreeUI_scrollBar_0();
      }
      
      internal function __setProp_nationTree_TechTreeUI_nationTree_0() : *
      {
         try
         {
            nationTree["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         nationTree.UIID = 22282247;
         nationTree.containerHeight = 610;
         nationTree.enabled = true;
         nationTree.enableInitCallback = false;
         nationTree.nodeHeight = 56;
         nationTree.nodeWidth = 132;
         nationTree.scrollBarBottomOffset = 2;
         nationTree.scrollBarRightOffset = 9;
         nationTree.scrollStepFactor = 64;
         nationTree.visible = true;
         try
         {
            nationTree["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_nationsBar_TechTreeUI_nationsBar_0() : *
      {
         try
         {
            nationsBar["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         nationsBar.UIID = 22282246;
         nationsBar.autoSize = "none";
         nationsBar.buttonWidth = 111;
         nationsBar.direction = "vertical";
         nationsBar.enabled = true;
         nationsBar.enableInitCallback = false;
         nationsBar.focusable = true;
         nationsBar.itemRendererName = "NationButtonSkinned";
         nationsBar.spacing = -8;
         nationsBar.tabVAlign = "center";
         nationsBar.visible = true;
         try
         {
            nationsBar["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_scrollBar_TechTreeUI_scrollBar_0() : *
      {
         try
         {
            scrollBar["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         scrollBar.UIID = 22282245;
         scrollBar.enableInitCallback = false;
         scrollBar.minThumbSize = 10;
         scrollBar.offsetBottom = 0;
         scrollBar.offsetTop = 0;
         scrollBar.scrollTarget = "";
         scrollBar.trackMode = "scrollPage";
         scrollBar.visible = true;
         try
         {
            scrollBar["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
   }
}

